"""The notebook panel (stage NB1): the page's notebook widget, driven by the plugin's declared
controls through panel_run, and refreshed by the ``notebook`` stream event the plugin sends after
any notebook tool ran, whoever called it.

Runs go through ``LocalSubprocessExecutor`` (``AGENT_CODE_EXEC_BACKEND=local``), as in
test_notebook.py: no Docker in the test environment.
"""
from __future__ import annotations

import base64
import json

import pytest

from agent_runtime import file_store, identity, panel_run, plugins, session_memory
from agent_runtime.code_execution import session_workspace_dir
from agent_runtime.plugins.manifest import validate_panel
from agent_runtime.plugins.packages import notebook as nbp

THREAD = "conv-nbpanel"
WORKSPACE_SESSION = f"{THREAD}::codeexec"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_CODE_EXEC_BACKEND", "local")
    monkeypatch.setenv("AGENT_CODE_EXEC", "1")
    monkeypatch.setenv("AGENT_PUBLIC_BASE_URL", "")
    monkeypatch.delenv("UPLOAD_FOLDER", raising=False)
    user = identity.set_user(identity.User(id="alice", role=4))
    session = file_store.set_session(THREAD)
    session_memory.clear_session(THREAD)
    plugins.reset_registry()
    yield tmp_path
    plugins.reset_registry()
    session_memory.clear_session(THREAD)
    file_store.reset_session(session)
    identity.reset_user(user)


def press(tool, **args):
    out = panel_run.run("notebook", tool, args, thread_id=THREAD)
    assert out["status"] == "ran", out
    return out, json.loads(out["content"])


def notebook_events(out):
    # The trace adds who sent it and its place in the stream.
    return [{k: v for k, v in e["data"].items() if k not in ("agent", "sequence")}
            for e in out["events"] if e["event"] == nbp.NOTEBOOK_EVENT]


def write_notebook(name, cells):
    ws = session_workspace_dir(WORKSPACE_SESSION)
    nb = json.loads(json.dumps(nbp.EMPTY))
    nb["cells"] = cells
    nbp.save(ws / name, nb)
    return ws / name


def code(src, outputs=()):
    return {"cell_type": "code", "id": "c", "metadata": {}, "execution_count": None,
            "outputs": list(outputs), "source": nbp._as_lines(src)}


# --- the declaration --------------------------------------------------------------------------

def test_the_panel_is_a_widget_whose_controls_name_only_the_plugins_tools():
    panel = nbp.PLUGIN.panel
    validate_panel("notebook", panel)
    assert panel["widget"] == "notebook"
    tools = {c["tool"] for c in panel["controls"] if c.get("action") == "tool"}
    assert tools == {"notebook_read", "notebook_run", "notebook_edit"}
    save = next(c for c in panel["controls"] if c.get("label") == "Save cell")
    assert save["args"]["action"] == "replace", "the Save button can only replace a cell"
    prompts = [c for c in panel["controls"] if c.get("action") == "prompt"]
    assert [p["label"] for p in prompts] == ["Explain", "Fix", "Extend"]
    assert all("{index}" in p["template"] and "{source}" in p["template"] for p in prompts)
    text = " ".join(c.get("text", "") for c in panel["controls"])
    assert "restarts from the top" in text and "no network" in text
    assert nbp.NOTEBOOK_EVENT in nbp.PLUGIN.events


# --- opening ----------------------------------------------------------------------------------

def test_open_with_no_path_lists_the_conversations_notebooks():
    write_notebook("work/analysis.ipynb", [code("1 + 1")])
    write_notebook(".notebook/scratch.ipynb", [code("x")])
    rec = file_store.create_output_file("attached.ipynb", json.dumps(nbp.EMPTY))
    file_store.create_output_file("table.csv", "a,b\n1,2\n")
    out, got = press("notebook_read")
    listed = {n["path"]: n for n in got["notebooks"]}
    assert set(listed) == {"work/analysis.ipynb", "attached.ipynb"}, "no run files, no csv"
    assert listed["attached.ipynb"]["file_id"] == rec["file_id"]
    assert notebook_events(out) == [{"notebooks": got["notebooks"]}]


def test_another_conversations_notebook_is_not_listed():
    other = file_store.set_session("someone-elses-conversation")
    file_store.create_output_file("theirs.ipynb", json.dumps(nbp.EMPTY))
    file_store.reset_session(other)
    _out, got = press("notebook_read")
    assert got["notebooks"] == []


def test_opening_a_notebook_sends_every_cell_whole_with_its_outputs():
    png = base64.b64encode(b"\x89PNG fake image bytes").decode()
    long = "line\n" * 2000
    write_notebook("a.ipynb", [
        {"cell_type": "markdown", "id": "m", "metadata": {}, "source": ["# Title\n", "Some *text*"]},
        code("print('x')", [{"output_type": "stream", "name": "stdout", "text": [long]}]),
        code("plot()", [{"output_type": "display_data", "metadata": {},
                         "data": {"image/png": png + "\n", "text/plain": ["<Figure>"]}}]),
    ])
    out, got = press("notebook_read", path="a.ipynb")
    assert got["ok"] and png not in json.dumps(got), "the model reads an image by its size"
    [view] = notebook_events(out)
    assert view["path"] == "a.ipynb" and view["by"] == "notebook_read"
    assert [c["type"] for c in view["cells"]] == ["markdown", "code", "code"]
    assert view["cells"][0]["source"] == "# Title\nSome *text*"
    assert view["cells"][1]["outputs"][0]["text"] == long, "the panel's text is not the model's clip"
    assert view["cells"][2]["outputs"][0] == {"type": "display_data", "text": "<Figure>", "png": png}


def test_images_past_the_events_budget_are_named_not_sent(monkeypatch):
    monkeypatch.setattr(nbp, "EVENT_IMAGE_CHARS", 100)
    small, big = "A" * 60, "B" * 80
    image = lambda raw: {"output_type": "display_data", "metadata": {}, "data": {"image/png": raw}}
    view = nbp.panel_view({"cells": [code("a", [image(small)]), code("b", [image(big)])]}, "x.ipynb")
    assert view["cells"][0]["outputs"][0]["png"] == small
    assert "png" not in view["cells"][1]["outputs"][0]
    assert view["cells"][1]["outputs"][0]["image_omitted"].startswith("image/png")


# --- editing and running ----------------------------------------------------------------------

def test_save_cell_replaces_the_source_and_the_panel_gets_the_saved_file():
    path = write_notebook("a.ipynb", [code("x = 1"), code("print(y)")])
    out, got = press("notebook_edit", path="a.ipynb", action="replace", index=1,
                     source="print(x + 1)\n")
    assert got["ok"]
    saved = json.loads(path.read_text())
    assert nbp.source_of(saved["cells"][1]) == "print(x + 1)\n"
    [view] = notebook_events(out)
    assert view["cells"][1]["source"] == "print(x + 1)\n" and view["by"] == "notebook_edit"
    rows = [r for r in session_memory.get_session_actions(THREAD) if r.get("tool") == "notebook_edit"]
    assert rows and rows[-1]["via"] == "panel", "the agent's next turn knows the user saved it"


def test_save_cell_cannot_delete_or_insert():
    write_notebook("a.ipynb", [code("x = 1")])
    for action in ("delete", "insert"):
        with pytest.raises(panel_run.PanelRunError, match="sends action='replace'"):
            panel_run.run("notebook", "notebook_edit", {"path": "a.ipynb", "action": action,
                                                        "index": 0}, thread_id=THREAD)


def test_run_all_and_run_up_to_here_write_outputs_the_panel_shows():
    path = write_notebook("a.ipynb", [code("v = 6 * 7\nprint(v)"), code("print(undefined_name)"),
                                      code("print('after')")])
    out, got = press("notebook_run", path="a.ipynb", upto=0)
    assert got["ok"] and [c["index"] for c in got["ran"]] == [0]
    [view] = notebook_events(out)
    assert view["run"] == {"ok": True, "upto": 0}
    assert view["cells"][0]["outputs"] == [{"type": "stdout", "text": "42\n"}]
    assert view["cells"][1]["outputs"] == []

    out, got = press("notebook_run", path="a.ipynb")
    [view] = notebook_events(out)
    assert not got["ok"] and view["run"]["error_cell"] == 1 and view["run"]["ok"] is False
    err = view["cells"][1]["outputs"][0]
    assert err["type"] == "error" and err["ename"] == "NameError"
    assert "undefined_name" in err["traceback"]
    saved = json.loads(path.read_text())
    on_screen = [[o.get("text") or o.get("ename") for o in c.get("outputs", [])] for c in view["cells"]]
    in_file = [[nbp.source_of({"source": o.get("text")}) if o.get("output_type") == "stream"
                else o.get("ename") for o in c.get("outputs", [])] for c in saved["cells"]]
    assert on_screen == in_file, "what the panel shows is what the .ipynb holds"


def test_a_chat_only_turn_is_sent_no_notebook():
    from agent_runtime import client_profile

    write_notebook("a.ipynb", [code("x = 1")])
    token = client_profile._CHAT_ONLY.set(True)
    try:
        out, _got = press("notebook_read", path="a.ipynb")
    finally:
        client_profile._CHAT_ONLY.reset(token)
    assert notebook_events(out) == []


def test_naming_the_attachment_by_file_id_keeps_the_working_copy():
    """Measured in the browser (stage NB1): the user saved a cell and ran the notebook from the
    panel, then asked the agent to fix a cell. The agent named the notebook by its file_id, and the
    attachment was copied over the working copy: the saved cell and every output were gone."""
    rec = file_store.create_output_file("growth.ipynb", json.dumps({**nbp.EMPTY, "cells": [code("x = 1")]}))
    write_notebook("growth.ipynb", [code("x = 2", [{"output_type": "stream", "name": "stdout", "text": "2\n"}])])
    _out, got = press("notebook_read", path=rec["file_id"])
    assert got["ok"] and got["path"] == "growth.ipynb"
    assert got["cells"][0]["source"] == "x = 2" and got["cells"][0]["outputs"], "the user's copy stands"


def test_a_turns_run_executes_the_working_copy_not_the_attachment_of_the_same_name():
    """Measured in the browser (stage NB1): in the agent's turn the attachments are the run's
    inputs, and the attached growth.ipynb was staged over the working copy. The run executed the
    original, wrote its outputs into it, and that came back as the working copy: the user's saved
    cell was reverted and the agent's fix was never what ran."""
    rec = file_store.create_output_file("growth.ipynb", json.dumps(
        {**nbp.EMPTY, "cells": [code("print('original')")]}))
    write_notebook("growth.ipynb", [code("print('edited')")])
    tools = {t.name: t for t in nbp.make_notebook_tools(WORKSPACE_SESSION, [rec["file_id"]])}
    got = json.loads(tools["notebook_run"].invoke({"path": "growth.ipynb"}))
    assert got["ok"], got
    assert got["ran"][0]["source"] == "print('edited')"
    assert got["ran"][0]["outputs"] == [{"type": "stdout", "text": "edited\n"}]
