"""The notebook pane's kernel chip says what the kernel is doing (stage 325).

Before, the chip read ``busy`` only while the PANE ran a cell, ``idle`` whenever a kernel process
existed, and ``no kernel`` until the first cell ran. On 2026-12-09 the hub reported a
conversation's kernel ``busy`` through the whole 423 s run of an OSMnx download that the agent had
started, and the chip said idle the entire time. A notebook just opened said "no kernel".

The kernels here are hub channels over a fake hub (as in test_hub_kernel.py), so no ipykernel is
needed: what is under test is the state the host reports, not a kernel.
"""
from __future__ import annotations

import json
import queue
import threading
import time

import pytest

from agent_runtime import file_store, identity, live_kernels, panel_run, plugins, session_memory
from agent_runtime.code_execution import session_workspace_dir
from agent_runtime.plugins.manifest import PluginError, validate_panel
from agent_runtime.plugins.packages import notebook as nbp
from agent_runtime.plugins.packages.notebook import kernel_tools, live
from agent_runtime.plugins.packages.platform_jupyter import hub_kernel

THREAD = "conv-kchip"
WS_SESSION = f"{THREAD}::codeexec"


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
    live_kernels.shutdown_all()
    session_memory.clear_session(THREAD)
    file_store.reset_session(session)
    identity.reset_user(user)


class FakeWS:
    def __init__(self):
        self.inbox, self.closed = queue.Queue(), False

    def send(self, text):
        msg = json.loads(text)
        kind = msg["header"]["msg_type"]

        def reply(channel, kind, content=None):
            return json.dumps({"channel": channel, "header": {"msg_type": kind, "msg_id": "r"}, "msg_type": kind,
                               "parent_header": {"msg_id": msg["header"]["msg_id"]}, "content": content or {}})
        if kind == "execute_request":
            self.inbox.put(reply("shell", "execute_reply", {"status": "ok", "execution_count": 1}))
            self.inbox.put(reply("iopub", "status", {"execution_state": "idle"}))

    def recv(self, timeout=None):
        try:
            return self.inbox.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError from None

    def close(self):
        self.closed = True


class StateHub:
    """A hub whose kernel REST answer is ``state`` (or a 404 once ``gone``)."""

    server_url = "http://hub/user/alice/"

    def __init__(self):
        self.state, self.gone, self.sessions = "idle", False, 0

    def ensure_server(self):
        return self.server_url

    def make_dir(self, path):
        pass

    def start_session(self, path, kernel):
        self.sessions += 1
        return f"sess-{self.sessions}", f"kern-{self.sessions}"

    def connect(self, kernel_id, session=""):
        return FakeWS()

    def call(self, method, url, **kw):
        assert method == "GET" and url.startswith(self.server_url + "api/kernels/")
        return (404, {"message": "gone"}) if self.gone else (200, {"execution_state": self.state})

    def interrupt(self, kernel_id):
        pass

    def end_session(self, session_id):
        pass


@pytest.fixture
def hub(monkeypatch):
    the_hub = StateHub()
    starts = []

    def launch(workspace, path):
        starts.append(path)
        time.sleep(0.05)                        # long enough for a second start to arrive meanwhile
        return hub_kernel.HubChannel(the_hub, path)

    monkeypatch.setitem(live_kernels.LAUNCHERS, "hub", launch)
    monkeypatch.setitem(live_kernels.AVAILABLE, "hub", lambda: True)
    monkeypatch.setenv(live_kernels.BACKEND_ENV, "hub")
    the_hub.starts = starts
    return the_hub


def ws():
    return session_workspace_dir(WS_SESSION)


def write(name, sources):
    nb = json.loads(json.dumps(nbp.EMPTY))
    nb["cells"] = [{"cell_type": "code", "id": f"c{i}", "metadata": {}, "execution_count": None,
                    "outputs": [], "source": nbp._as_lines(s)} for i, s in enumerate(sources)]
    nbp.save(ws() / name, nb)


def action(name, act):
    return kernel_tools.kernel_action(ws=ws(), rel=name, action=act, session=WS_SESSION)


def test_the_status_says_busy_while_a_request_holds_the_kernel_and_asks_the_hub_otherwise(hub):
    write("a.ipynb", ["1"])
    assert action("a.ipynb", "status")["kernel"] == {"state": "none"}
    started = action("a.ipynb", "start")
    assert started["ok"] and started["kernel"]["state"] == "running" and started["kernel"]["activity"] == "idle"
    kernel = live_kernels.get(ws(), "a.ipynb")
    with kernel.lock:
        kernel.current = 3
        busy = action("a.ipynb", "status")["kernel"]
        assert busy["activity"] == "busy" and busy["cell"] == 3, "the agent's or the pane's run, and its cell"
        kernel.current = None
    hub.state = "busy"
    assert action("a.ipynb", "status")["kernel"]["activity"] == "busy", "a cell run from JupyterLab"
    hub.state = "starting"
    assert action("a.ipynb", "status")["kernel"]["activity"] == "idle", \
        "the hub says starting until a kernel's first status message, long after it answered us"
    hub.state = "restarting"
    assert action("a.ipynb", "status")["kernel"]["activity"] == "restarting"
    hub.state = "idle"
    assert action("a.ipynb", "status")["kernel"]["activity"] == "idle"
    assert "activity" in kernel.status() and kernel.status()["activity"] == "idle", \
        "without probe nothing is asked of the hub, and a free lock is idle"


def test_a_kernel_the_hub_culled_reads_as_no_kernel_and_is_forgotten(hub):
    write("a.ipynb", ["1"])
    action("a.ipynb", "start")
    hub.gone = True
    got = action("a.ipynb", "status")
    assert got["kernel"] == {"state": "none"} and "stopped" in got["note"]
    assert live_kernels.get(ws(), "a.ipynb") is None


class Ready(live_kernels.KernelChannel):
    """A sandboxed kernel that has started."""
    backend = "docker"

    def recv(self, timeout=None):
        return {"bridge": "ready"}


@pytest.mark.parametrize("limit", [live_kernels.MAX_ENV, live_kernels.EACH_ENV])
def test_opening_starts_a_kernel_once_and_never_at_another_notebooks_expense(monkeypatch, limit):
    starts = []
    monkeypatch.setattr(live_kernels, "_launch", lambda *a, **k: starts.append(1) or Ready())
    monkeypatch.setenv(limit, "1")
    write("a.ipynb", ["1"])
    write("b.ipynb", ["2"])
    first = action("a.ipynb", "start")
    again = action("a.ipynb", "start")
    assert first["ok"] and again["ok"] and len(starts) == 1, "a second open reuses the kernel"
    other = action("b.ipynb", "start")
    assert not other["ok"] and other["error"] == live_kernels.NO_ROOM and other["kernel"] == {"state": "none"}
    assert live_kernels.get(ws(), "a.ipynb") is not None, "a.ipynb kept its kernel and its variables"
    assert live_kernels._STARTING == [], "no place is held for the kernel that did not start"


def test_opening_starts_a_kernel_in_the_sandbox_for_someone_the_hub_does_not_let_in(hub, monkeypatch):
    allowed = [True]

    def launch(workspace, path):
        allowed[0] = False                      # as hub_auth.Refused is remembered (stage 368)
        raise live_kernels.KernelUnavailable("the hub does not let you in")
    monkeypatch.setitem(live_kernels.LAUNCHERS, "hub", launch)
    monkeypatch.setitem(live_kernels.AVAILABLE, "hub", lambda: allowed[0])
    monkeypatch.setattr(live_kernels, "_launch", lambda *a, **k: Ready())
    write("a.ipynb", ["1"])
    got = action("a.ipynb", "start")
    assert got["ok"] and got["kernel"]["backend"] == "docker", got


def test_the_agent_hears_that_a_kernel_the_pane_started_is_new_and_why_the_last_one_went(hub):
    write("a.ipynb", ["x = 1", "x + 1"])
    t = {x.name: x for x in nbp.make_notebook_tools(WS_SESSION, None)}

    def run(cells):
        return json.loads(t["notebook_execute"].invoke({"path": "a.ipynb", "cells": cells}))
    assert run("0")["new_kernel"]
    with live_kernels._LOCK:
        gone = live_kernels._take(live_kernels._key(ws(), "a.ipynb"), "nobody used it for 30 minutes")
    live_kernels._end(gone)
    action("a.ipynb", "start")                  # the page was loaded again
    got = run("1")
    assert got["new_kernel"] and any("nobody used it" in n for n in got["notes"]), got
    assert any("have not run in it" in n for n in got["notes"])
    assert "new_kernel" not in run("1")


def test_two_starts_at_once_share_one_kernel(hub):
    """The pane starts a kernel when the notebook opens while the agent's first cell starts one:
    start() shuts down the kernel there first, so unserialised, one caller would be left holding a
    kernel the other had just stopped."""
    write("a.ipynb", ["1"])
    got = []
    threads = [threading.Thread(target=lambda: got.append(live_kernels.ensure(ws(), "a.ipynb")))
               for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert hub.starts == ["a.ipynb"]
    assert got[0][0] is got[1][0] and sorted(g[2] for g in got) == [False, True]
    assert got[0][0].channel.alive()


def test_a_run_reports_busy_as_each_cell_starts(hub, monkeypatch):
    write("a.ipynb", ["x = 1", "x + 1"])
    sent = []
    monkeypatch.setattr("agent_runtime.streaming_trace.emit_trace_event", lambda e, d: sent.append((e, d)))
    t = {x.name: x for x in nbp.make_notebook_tools(WS_SESSION, None)}
    got = json.loads(t["notebook_execute"].invoke({"path": "a.ipynb", "cells": "0-1"}))
    assert got["ok"], got
    whole = [d for e, d in sent if e == live.EVENT and "notebook" in d]
    assert [d["tool"] for d in whole] == ["notebook_execute"], "the notebook once, as the run starts (stage 328)"
    progress = [d for e, d in sent if e == live.EVENT and "cell" in d]
    # Each cell sends itself cleared as it starts (stage 328), then as it ends.
    starts = [d for d in progress if not d["cell"]["outputs"] and d["cell"]["execution_count"] is None]
    assert [(d["path"], d["kernel"]["activity"], d["kernel"]["cell"]) for d in starts] == \
        [("a.ipynb", "busy", 0), ("a.ipynb", "busy", 1)]
    assert all(d["kernel"]["activity"] == "busy" for d in progress)
    assert all("notebook" not in d for d in progress), "the run's events carry one cell, not the notebook"
    assert got["kernel"]["activity"] == "idle", "the run's result is sent after the lock is released"
    assert "cell" not in got["kernel"] and live_kernels.get(ws(), "a.ipynb").current is None


def test_a_status_or_start_sends_the_kernel_alone_and_an_edit_the_notebook(hub, monkeypatch):
    write("a.ipynb", ["1"])
    sent = []
    monkeypatch.setattr("agent_runtime.streaming_trace.emit_trace_event", lambda e, d: sent.append((e, d)))
    ctx = plugins.TurnContext(peer="analyze", thread_id="t")
    monkeypatch.setattr(ctx, "child_thread", lambda role: WS_SESSION)
    state = {"state": "running", "activity": "idle"}
    for act in ("status", "start"):
        live.after_tool({"name": "notebook_kernel", "args": {"path": "a.ipynb", "action": act}},
                        {"content": json.dumps({"ok": True, "path": "a.ipynb", "kernel": state})}, ctx)
    live.after_tool({"name": "notebook_edit", "args": {}}, {"content": json.dumps({"ok": True, "path": "a.ipynb"})}, ctx)
    assert [sorted(d) for _, d in sent] == [["kernel", "path"], ["kernel", "path"],
                                            ["kernel", "notebook", "ok", "path", "tool"]]


def test_the_chips_poll_leaves_no_ledger_row_and_a_start_does(hub):
    write("a.ipynb", ["1"])
    out = panel_run.run("notebook", "notebook_kernel", {"path": "a.ipynb", "action": "start"}, thread_id=THREAD)
    assert out["status"] == "ran" and json.loads(out["content"])["ok"], out
    for _ in range(3):
        polled = panel_run.run("notebook", "notebook_kernel", {"path": "a.ipynb", "action": "status"},
                               thread_id=THREAD)
        assert json.loads(polled["content"])["kernel"]["state"] == "running"
    rows = [r for r in session_memory.get_session_actions(THREAD) if r.get("tool") == "notebook_kernel"]
    assert len(rows) == 1, f"the start is recorded and the three polls are not: {rows}"
    with pytest.raises(panel_run.PanelRunError, match="sends action="):
        panel_run.run("notebook", "notebook_kernel", {"path": "a.ipynb", "action": "shutdown"}, thread_id=THREAD)


def test_record_is_true_or_false():
    panel = json.loads(json.dumps(nbp.PLUGIN.panel))
    validate_panel("notebook", panel)
    status = next(c for c in panel["controls"] if c.get("label") == "Kernel status")
    assert status["record"] is False and status["args"]["action"] == "status"
    status["record"] = "no"
    with pytest.raises(PluginError, match="record must be true or false"):
        validate_panel("notebook", panel)
