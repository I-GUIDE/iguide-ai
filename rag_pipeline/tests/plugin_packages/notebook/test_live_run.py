"""The notebook pane follows the agent's run cell by cell, and a failed cell names the next step
(stage 328).

Asked 2026-12-09: "When the agent modify the notebook or run the notebook, these activities should
be reflected in the notebook panel ... When asked to run the agent should try to run the notebook
cell by cell within the notebook panel. It should be able to make changes and fix bugs in place."

Before, notebook_execute wrote every cell's outputs into the file after its last cell, so a run of
nineteen cells showed nothing in the pane but a busy chip until it returned, and a turn that
stopped mid-run saved none of it. In the user's conversation that day the agent, told "Just edit
and run the notebook", proposed nbconvert through hub_shell; told "Can you fix this notebook", it
made a second notebook and checked it by parsing. The cell it kept failing on (OSMnx against the
Overpass API) failed on the hub's network, which no edit could change.

Kernels here are hub channels over a fake hub that prints and raises (see test_kernel_chip.py).
"""
from __future__ import annotations

import json

import pytest

from agent_runtime import live_kernels
from agent_runtime.plugins.packages import notebook as nbp
from agent_runtime.plugins.packages.notebook import kernel_tools, live, protocol
from agent_runtime.plugins.packages.platform_jupyter import hub_kernel

from .test_kernel_chip import WS_SESSION, FakeWS, StateHub, env, write, ws  # noqa: F401 - env is autouse

REFUSED_TB = ["ConnectionRefusedError: [Errno 111] Connection refused",
              "urllib3.exceptions.NewConnectionError: Failed to establish a new connection",
              "UnboundLocalError: local variable 'response' referenced before assignment"]


class PrintingWS(FakeWS):
    """A kernel that prints ``ran <code>`` for each cell, raises for a cell holding ``boom``, and
    fails OSMnx's way (UnboundLocalError over a refused connection) for one holding ``overpass``."""

    def send(self, text):
        msg = json.loads(text)
        if msg["header"]["msg_type"] != "execute_request":
            return
        code = msg["content"]["code"]

        def put(channel, kind, content):
            self.inbox.put(json.dumps({"channel": channel, "header": {"msg_type": kind, "msg_id": "r"},
                                       "msg_type": kind, "parent_header": {"msg_id": msg["header"]["msg_id"]},
                                       "content": content}))
        put("iopub", "stream", {"name": "stdout", "text": f"ran {code}\n"})
        if "boom" in code:
            put("iopub", "error", {"ename": "ValueError", "evalue": "bad value", "traceback": ["ValueError: bad value"]})
            put("shell", "execute_reply", {"status": "error", "execution_count": 2})
        elif "overpass" in code:
            put("iopub", "error", {"ename": "UnboundLocalError",
                                   "evalue": "local variable 'response' referenced before assignment",
                                   "traceback": REFUSED_TB})
            put("shell", "execute_reply", {"status": "error", "execution_count": 2})
        else:
            put("shell", "execute_reply", {"status": "ok", "execution_count": 1})
        put("iopub", "status", {"execution_state": "idle"})


class PrintingHub(StateHub):
    def connect(self, kernel_id, session=""):
        return PrintingWS()


@pytest.fixture
def hub(monkeypatch):
    the_hub = PrintingHub()
    monkeypatch.setitem(live_kernels.LAUNCHERS, "hub", lambda workspace, path: hub_kernel.HubChannel(the_hub, path))
    monkeypatch.setitem(live_kernels.AVAILABLE, "hub", lambda: True)
    monkeypatch.setenv(live_kernels.BACKEND_ENV, "hub")
    return the_hub


def run(cells, monkeypatch, on_event=None):
    sent = []

    def emit(event, data):
        sent.append(data)
        if on_event:
            on_event(data)
    monkeypatch.setattr("agent_runtime.streaming_trace.emit_trace_event", emit)
    tools = {t.name: t for t in nbp.make_notebook_tools(WS_SESSION, None)}
    return json.loads(tools["notebook_execute"].invoke({"path": "a.ipynb", "cells": cells})), sent


def saved(index):
    return nbp.load(ws() / "a.ipynb")["cells"][index]


def test_each_cell_shows_as_it_starts_and_runs_and_is_saved_before_the_next(hub, monkeypatch):
    write("a.ipynb", ["x = 1", "print(x)"])
    nb = nbp.load(ws() / "a.ipynb")
    nb["cells"][1]["outputs"] = [{"output_type": "stream", "name": "stdout", "text": ["an old run\n"]}]
    nbp.save(ws() / "a.ipynb", nb)
    seen_on_disk = {}

    def look(data):
        cell = data.get("cell") or {}
        if cell.get("index") == 1 and cell.get("execution_count") is None and not cell.get("outputs"):
            seen_on_disk["cell 0 when cell 1 started"] = saved(0)["outputs"]

    got, sent = run("", monkeypatch, look)
    assert got["ok"], got
    first, sent = sent[0], sent[1:]
    assert first["tool"] == "notebook_execute" and len(first["notebook"]["cells"]) == 2, \
        "the whole notebook as the run starts, so the pane can bring it forward and has every cell"
    assert all("notebook" not in d and d["path"] == "a.ipynb" for d in sent)
    for i, code in enumerate(["x = 1", "print(x)"]):
        mine = [d["cell"] for d in sent if d["cell"]["index"] == i]
        assert mine[0]["outputs"] == [] and mine[0]["execution_count"] is None, "cleared as it starts"
        assert mine[0]["source"] == code, "the pane matches it by its source"
        assert any(c["outputs"] and c["execution_count"] is None for c in mine), "output while it runs"
        assert mine[-1]["outputs"] == [{"output_type": "stream", "name": "stdout", "text": [f"ran {code}\n"]}]
        assert mine[-1]["execution_count"] == 1
    assert seen_on_disk["cell 0 when cell 1 started"] == [
        {"output_type": "stream", "name": "stdout", "text": ["ran x = 1\n"]}], \
        "a turn that stops mid-run keeps what already ran"


def test_a_cell_edited_while_it_ran_keeps_its_new_source_and_gets_no_outputs(hub, monkeypatch):
    write("a.ipynb", ["x = 1"])

    def edit_meanwhile(data):
        if "cell" in data and not data["cell"]["outputs"]:
            nb = nbp.load(ws() / "a.ipynb")
            nb["cells"][0]["source"] = ["x = 2"]
            nbp.save(ws() / "a.ipynb", nb)
    got, _ = run("0", monkeypatch, edit_meanwhile)
    assert saved(0)["source"] == ["x = 2"] and saved(0)["outputs"] == []
    assert got["not_written"]["cells"] == [0]


def test_a_failed_cell_names_fixing_it_in_place_and_going_on_from_it(hub, monkeypatch):
    write("a.ipynb", ["x = 1", "boom", "y = 2"])
    got, _ = run("", monkeypatch)
    assert not got["ok"] and got["error"]["cell"] == 1
    assert "notebook_edit" in got["next"] and "index=1" in got["next"] and "cells='1-'" in got["next"]
    assert saved(1)["outputs"][-1]["ename"] == "ValueError", "the error is in the notebook the user sees"
    assert saved(2)["outputs"] == [], "the run stopped at the error"


def test_a_cell_that_could_not_reach_the_network_says_an_edit_will_not_change_that(hub, monkeypatch):
    """The user's hub, 2026-12-09: OSMnx's Overpass request was refused, and OSMnx reported it as an
    UnboundLocalError. The words that say so are in the traceback, not the error's name."""
    write("a.ipynb", ["import osmnx", "overpass()"])
    got, _ = run("", monkeypatch)
    assert got["error"]["ename"] == "UnboundLocalError"
    assert "could not reach a network service" in got["next"] and "Connection refused" in got["next"]
    assert "hub" in got["next"] and "can be fixed where it is" not in got["next"]


def test_the_protocol_reports_outputs_as_they_change_and_survives_a_failing_view():
    ws_ = PrintingWS()
    seen = []

    def view(outputs, count):
        seen.append(len(outputs()))
        raise RuntimeError("a view that fails")
    got = protocol.execute(ws_, "1", "s", 5, on_output=view)
    assert seen == [1] and got["outputs"][0]["text"] == ["ran 1\n"]


def test_what_a_long_run_sends_while_it_runs_is_bounded(monkeypatch):
    """Each event stays in the turn's log (stage 361), so a cell that prints for ten minutes must not fill it."""
    sent = []
    monkeypatch.setattr(live, "cell_event", lambda rel, i, cell, kernel=None: sent.append(cell["outputs"]))
    monkeypatch.setattr(kernel_tools, "STREAM_SECONDS", 0)
    asked = []

    def outputs():
        asked.append(1)
        return [{"output_type": "stream", "name": "stdout", "text": ["a line\n"] * 10_000 + ["the last line\n"]}]
    show = kernel_tools._streamer("a.ipynb", 0, "loop()", None)
    for _ in range(1000):
        show(outputs, None)
    assert all(len(o[0]["text"]) < kernel_tools.STREAM_TEXT + 100 for o in sent)
    assert sent[0][0]["text"].endswith("the last line\n") and "characters before this" in sent[0][0]["text"]
    assert len(json.dumps(sent)) < kernel_tools.STREAM_MOST * 1.1
    assert len(asked) == len(sent) < 1000, "outputs that are not shown are not gone over"


def test_the_descriptions_say_how_a_run_shows_and_how_to_go_on_from_a_fix():
    tools = {t.name: t.description for t in nbp.make_notebook_tools(WS_SESSION, None)}
    assert "'4-'" in tools["notebook_execute"] and "pane" in tools["notebook_execute"]
    assert "not the kernel" in tools["notebook_run"]
    text = " ".join(nbp.prompt_sections(None))
    assert "notebook_execute" in text and "notebook_edit" in text
