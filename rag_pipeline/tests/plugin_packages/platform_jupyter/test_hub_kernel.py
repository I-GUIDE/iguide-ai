"""A live notebook kernel on a JupyterHub instead of the sandbox (stage 193.3).

Offline: ``HubChannel`` against a fake hub and websocket (the contract ``live_kernels`` drives),
the backend switch, and the mode gate. With ipykernel: ``notebook_execute`` on a kernel whose
backend is not the sandbox. Against a real hub, opt in with ``AGENT_TEST_JUPYTERHUB_URL``,
``_USER`` and ``_TOKEN`` (a loopback hub; ``scripts/local_jupyterhub/`` starts one)."""
from __future__ import annotations

import importlib.util
import json
import os
import queue
import threading
import time

import pytest

from agent_runtime import file_store, identity, live_kernels, turn_control
from agent_runtime.code_execution import LocalSubprocessExecutor, session_workspace_dir
from agent_runtime.plugins.packages import notebook as nbp
from agent_runtime.plugins.packages.platform_jupyter import hub_kernel
from agent_runtime.plugins.packages.platform_jupyter.hub import HubError

SESSION = "conv-hubkernel"


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_PUBLIC_BASE_URL", "")
    monkeypatch.delenv(live_kernels.BACKEND_ENV, raising=False)
    user = identity.set_user(identity.User(id="alice", role=4))
    session = file_store.set_session(SESSION)
    yield tmp_path
    live_kernels.shutdown_all()
    file_store.reset_session(session)
    identity.reset_user(user)


# --- the channel, offline ---------------------------------------------------------------------

class FakeWS:
    """A kernel websocket: sent frames are recorded; ``answer`` decides what comes back."""

    def __init__(self, answer=None):
        self.sent, self.inbox, self.closed = [], queue.Queue(), False
        self.answer = answer or (lambda msg: [])

    def send(self, text):
        if self.closed:
            raise OSError("closed")
        msg = json.loads(text)
        self.sent.append(msg)
        for reply in self.answer(msg):
            self.inbox.put(json.dumps(reply))

    def recv(self, timeout=None):
        if self.closed:
            raise OSError("closed")
        try:
            return self.inbox.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError from None

    def close(self):
        self.closed = True


class FakeHub:
    def __init__(self, ws):
        self.ws, self.calls = ws, []

    def ensure_server(self):
        self.calls.append("ensure_server")
        return "http://hub/user/alice/"

    def make_dir(self, path):
        self.calls.append(f"mkdir {path}")

    def start_session(self, path, kernel):
        self.calls.append(f"session {path} {kernel}")
        return "sess-1", "kern-1"

    def connect(self, kernel_id, session=""):
        return self.ws

    def interrupt(self, kernel_id):
        self.calls.append("interrupt")

    def restart(self, kernel_id):
        self.calls.append("restart")
        return True

    def end_session(self, session_id):
        self.calls.append(f"end {session_id}")


def reply(msg, channel, kind, content=None):
    return {"channel": channel, "header": {"msg_type": kind, "msg_id": "r"}, "msg_type": kind,
            "parent_header": {"msg_id": msg["header"]["msg_id"]}, "content": content or {}}


def kernel_like(msg):
    """Answers an execute or kernel_info request on both channels, as a kernel does."""
    kind = msg["header"]["msg_type"]
    if kind == "execute_request":
        return [reply(msg, "iopub", "execute_result", {"data": {"text/plain": "42"}, "execution_count": 1}),
                reply(msg, "shell", "execute_reply", {"status": "ok", "execution_count": 1}),
                reply(msg, "iopub", "status", {"execution_state": "idle"})]
    if kind == "kernel_info_request":
        return [reply(msg, "shell", "kernel_info_reply"), reply(msg, "iopub", "status", {"execution_state": "idle"})]
    return []


def test_the_channel_opens_a_session_in_the_conversations_folder_and_says_ready():
    hub = FakeHub(FakeWS(kernel_like))
    ch = hub_kernel.HubChannel(hub, "iguide-agent/agentws_x/work/a.ipynb")
    assert hub.calls == ["ensure_server", "mkdir iguide-agent", "mkdir iguide-agent/agentws_x",
                         "mkdir iguide-agent/agentws_x/work", "session iguide-agent/agentws_x/work/a.ipynb python3"]
    assert live_kernels._wait_ready(ch, 5)["bridge"] == "ready"
    assert ch.where == "iguide-agent/agentws_x/work"


def test_a_cell_runs_over_the_websocket_and_the_operations_are_the_servers_calls():
    from agent_runtime.plugins.packages.notebook import protocol

    ws = FakeWS(kernel_like)
    hub = FakeHub(ws)
    ch = hub_kernel.HubChannel(hub, "f/a.ipynb")
    ch.recv(1)                                   # ready
    got = protocol.execute(ch, "6 * 7", "s", 5)
    assert got["outputs"][0]["data"]["text/plain"] == "42" and not got["timed_out"]
    ch.op("interrupt")
    ch.op("restart")
    assert ch.recv(1) == {"bridge": "restarted"}
    assert hub.calls[-2:] == ["interrupt", "restart"]
    assert ws.sent[-1]["header"]["msg_type"] == "kernel_info_request", "the restart waits for the new kernel"
    ch.op("shutdown")
    assert hub.calls[-1] == "end sess-1" and ws.closed and not ch.alive()


def test_a_restart_waits_for_iopub_not_only_shell(monkeypatch):
    """Measured on JupyterHub 6.2.0: shell can answer before iopub is subscribed again, and the
    request whose idle is lost then waits out its timeout (90 s, 1 run in 5)."""
    shell_only = lambda msg: [reply(msg, "shell", "kernel_info_reply")] if msg["header"]["msg_type"] == "kernel_info_request" else []
    monkeypatch.setattr(hub_kernel, "READY_SECONDS", 1.5)
    ch = hub_kernel.HubChannel(FakeHub(FakeWS(shell_only)), "a.ipynb")
    ch.recv(1)
    t0 = time.monotonic()
    ch.op("restart")
    assert ch.recv(1)["bridge"] == "error" and time.monotonic() - t0 >= 1.4
    answered_late = {"n": 0}

    def iopub_second_time(msg):
        if msg["header"]["msg_type"] != "kernel_info_request":
            return []
        answered_late["n"] += 1
        return kernel_like(msg) if answered_late["n"] >= 2 else [reply(msg, "shell", "kernel_info_reply")]

    ch = hub_kernel.HubChannel(FakeHub(FakeWS(iopub_second_time)), "a.ipynb")
    ch.recv(1)
    ch.op("restart")
    assert ch.recv(1) == {"bridge": "restarted"} and answered_late["n"] == 2


def test_a_closed_websocket_is_a_closed_channel():
    ws = FakeWS()
    ch = hub_kernel.HubChannel(FakeHub(ws), "a.ipynb")
    ch.recv(1)
    ws.closed = True
    with pytest.raises(ConnectionError):
        ch.recv(1)
    assert not ch.alive()


# --- choosing the backend ---------------------------------------------------------------------

def test_the_sandbox_is_the_default_and_an_unknown_backend_names_the_known_ones(monkeypatch):
    assert live_kernels.chosen_backend() == "sandbox"
    assert "hub" in live_kernels.LAUNCHERS, "platform_jupyter registers its launcher"
    monkeypatch.setenv(live_kernels.BACKEND_ENV, "elsewhere")
    with pytest.raises(live_kernels.KernelUnavailable, match="known: sandbox, hub"):
        live_kernels.start(session_workspace_dir(SESSION), "a.ipynb", executor=LocalSubprocessExecutor())


def test_the_hub_kernel_is_for_local_and_dev_mode_with_the_hub_configured(monkeypatch):
    for name in ("AGENT_PLATFORM_JUPYTER_URL", "AGENT_PLATFORM_JUPYTER_USER", "AGENT_PLATFORM_JUPYTER_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT_MODE", "local")
    assert "not configured" in hub_kernel.allowed()
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", "http://127.0.0.1:8010")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_USER", "alice")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_TOKEN", "t")
    assert hub_kernel.allowed() is None
    monkeypatch.setenv("AGENT_MODE", "token")
    assert "local and dev mode only" in hub_kernel.allowed()
    with pytest.raises(live_kernels.KernelUnavailable, match="local and dev mode only"):
        hub_kernel.launch(session_workspace_dir(SESSION), "a.ipynb", hub_factory=lambda *a: None)


def test_a_kernel_goes_on_with_the_hub_token_its_user_has_now(monkeypatch):
    """It lives longer than the token it was started with, which the hub's own calls need (stage 362)."""
    from agent_runtime.plugins.packages import platform_jupyter as pj

    hub = FakeHub(FakeWS(kernel_like))
    hub.url, hub.user, hub.token = "http://hub", "alice", "first"
    ch = hub_kernel.HubChannel(hub, "f/a.ipynb")
    now = [("http://hub", "alice", "second")]
    monkeypatch.setattr(pj, "settings", lambda: now[0])
    ch.send(json.dumps({"op": "interrupt"}))
    assert hub.token == "second" and hub.calls[-1] == "interrupt"
    for other in (("http://hub", "bob", "theirs"), ("http://elsewhere", "alice", "x"), None):
        now[0] = other
        ch.send(json.dumps({"op": "interrupt"}))
        assert hub.token == "second"

    def refused():
        raise HubError("sign in again")

    monkeypatch.setattr(pj, "settings", refused)
    ch.send(json.dumps({"op": "shutdown"}))
    assert hub.token == "second" and hub.calls[-1] == "end sess-1"


def test_the_launcher_puts_each_conversation_in_its_own_folder(monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", "http://127.0.0.1:8010")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_USER", "alice")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_TOKEN", "t")
    hubs = []
    ws = session_workspace_dir(SESSION)
    ch = hub_kernel.launch(ws, "work/a.ipynb", hub_factory=lambda *a: hubs.append(FakeHub(FakeWS())) or hubs[-1])
    assert ch.where == f"iguide-agent/{ws.name}/work"
    # A copy from the hub (hub/<its path>, stage 193.4) runs beside its original there.
    ch = hub_kernel.launch(ws, "hub/work/rain.ipynb", hub_factory=lambda *a: hubs.append(FakeHub(FakeWS())) or hubs[-1])
    assert ch.where == "work" and hubs[-1].calls[-1] == "session work/rain.ipynb python3"
    assert hub_kernel.remote_path(ws, "hub/top.ipynb") == "top.ipynb"


def test_a_launcher_that_says_who_may_use_it_is_asked_for_each_caller(monkeypatch):
    who = {"alice"}
    monkeypatch.setitem(live_kernels.LAUNCHERS, "lab", lambda ws, path: None)
    monkeypatch.setitem(live_kernels.AVAILABLE, "lab", lambda: identity.current_user().id in who)
    monkeypatch.setenv(live_kernels.BACKEND_ENV, "lab")
    assert live_kernels.chosen_backend() == "lab" and live_kernels.elsewhere()
    who.clear()
    assert live_kernels.chosen_backend() == "sandbox" and not live_kernels.elsewhere()
    monkeypatch.delitem(live_kernels.AVAILABLE, "lab")
    assert live_kernels.chosen_backend() == "lab", "one that does not say is for everyone"


# --- notebook_execute on a kernel that is not in the sandbox ---------------------------------

kernel = pytest.mark.skipif(not importlib.util.find_spec("ipykernel"), reason="ipykernel is not installed")


@pytest.fixture
def here_and_there(monkeypatch):
    """A hub that refuses whoever is not in ``let_in``, and a sandbox whose kernel is a stand-in, so that
    both can be started without ipykernel. ``started`` has where, and ``installed`` what the host installed."""
    from types import SimpleNamespace

    from agent_runtime.plugins.packages.notebook import kernel_tools

    got = SimpleNamespace(let_in=True, why="the hub did not accept the platform sign-in", known=True,
                          started=[], installed=[], answer=kernel_like)

    def channel(backend):
        got.started.append(backend)
        ch = hub_kernel.HubChannel(FakeHub(FakeWS(lambda msg: got.answer(msg))), "w/a.ipynb")
        ch.backend = backend
        return ch

    def on_the_hub(workspace, path):
        if not got.let_in:
            got.known = False                 # as hub_auth remembers it
            raise live_kernels.KernelUnavailable(got.why)
        return channel("hub")

    monkeypatch.setitem(live_kernels.LAUNCHERS, "hub", on_the_hub)
    monkeypatch.setitem(live_kernels.AVAILABLE, "hub", lambda: got.known)
    monkeypatch.setenv(live_kernels.BACKEND_ENV, "hub")
    monkeypatch.setattr(live_kernels, "_launch", lambda *a, **kw: channel("docker"))
    monkeypatch.setattr(kernel_tools, "_install", lambda ex, session, code, deps: (got.installed.extend(deps), (deps, None))[1])
    return got


def _runs_a_cell(**args):
    t = {x.name: x for x in nbp.make_notebook_tools(SESSION, None, executor=LocalSubprocessExecutor())}
    assert json.loads(t["notebook_edit"].invoke({"path": "a.ipynb", "action": "insert", "source": "6 * 7"}))["ok"]
    return json.loads(t["notebook_execute"].invoke({"path": "a.ipynb", "cells": "0", **args}))


def test_whom_the_hub_turns_away_gets_their_kernel_in_the_sandbox_in_the_same_call(here_and_there):
    """They got none at all, only the hub's refusal (stage 368)."""
    here_and_there.let_in = False
    got = _runs_a_cell(dependencies=["shapely"])
    assert got["ok"] and got["kernel"]["backend"] == "docker" and got["ran"][0]["outputs"][0]["text"] == "42", got
    assert here_and_there.started == ["docker"]
    assert here_and_there.installed == ["shapely"], "which the hub's own packages had made needless there"
    assert "hub" not in json.dumps(got), "nothing is said of a hub that they do not have"


def test_a_hub_that_only_fails_is_not_left_for_the_sandbox(here_and_there, monkeypatch):
    """Its files are there: a kernel here would run the notebook without them, and say nothing of it."""
    here_and_there.let_in, here_and_there.why = False, "the hub's server did not start in 300 s"
    monkeypatch.setitem(live_kernels.AVAILABLE, "hub", lambda: True)
    got = _runs_a_cell()
    assert got["ok"] is False and "did not start in 300 s" in got["error"] and here_and_there.started == []


def test_a_cell_that_looked_for_a_network_says_that_the_sandbox_has_none(here_and_there):
    from agent_runtime import code_execution as ce

    def no_name(msg):
        if msg["header"]["msg_type"] != "execute_request":
            return kernel_like(msg)
        error = {"ename": "gaierror", "evalue": "[Errno -3] Temporary failure in name resolution", "traceback": []}
        return [reply(msg, "iopub", "error", error), reply(msg, "shell", "execute_reply", {"status": "error"}),
                reply(msg, "iopub", "status", {"execution_state": "idle"})]

    here_and_there.answer = no_name
    here_and_there.known = False
    got = _runs_a_cell()
    assert got["ok"] is False and got["kernel"]["backend"] == "docker"
    assert got["no_network"] is True and got["notes"][0] == ce.NO_NETWORK
    assert ce.went_without({"content": json.dumps(got)}) == "network"
    live_kernels.shutdown_all()
    first, second = _runs_a_cell(cells="1")["notes"]
    assert first == ce.NO_NETWORK and "new kernel" in second, "before what else there is to say"
    here_and_there.known = True
    live_kernels.shutdown_all()
    got = _runs_a_cell()
    assert got["kernel"]["backend"] == "hub" and "no_network" not in got, "on the hub it is the host that failed"


@kernel
def test_a_kernel_elsewhere_installs_nothing_in_the_sandbox_and_says_where_files_go(monkeypatch):
    """A local kernel stands in for the hub's: what is under test is what execute_cells does for
    a backend that is not the sandbox."""
    def elsewhere(workspace, path):
        ch = live_kernels._launch(LocalSubprocessExecutor(), workspace, "", None)
        ch.backend, ch.where = "hub", "iguide-agent/x"
        return ch

    monkeypatch.setitem(live_kernels.LAUNCHERS, "hub", elsewhere)
    monkeypatch.setitem(live_kernels.AVAILABLE, "hub", lambda: True)
    monkeypatch.setenv(live_kernels.BACKEND_ENV, "hub")
    from agent_runtime.plugins.packages.notebook import kernel_tools

    monkeypatch.setattr(kernel_tools, "_install", lambda *a, **k: pytest.fail("the sandbox install ran"))
    t = {x.name: x for x in nbp.make_notebook_tools(SESSION, None, executor=LocalSubprocessExecutor())}
    assert json.loads(t["notebook_edit"].invoke({"path": "a.ipynb", "action": "insert", "source": "6 * 7"}))["ok"]
    got = json.loads(t["notebook_execute"].invoke({"path": "a.ipynb", "cells": "0", "dependencies": ["shapely"]}))
    assert got["ok"] and got["kernel"]["backend"] == "hub", got
    assert any("not installed: shapely" in n and "%pip install" in n for n in got["notes"])
    assert any("runs on the hub" in n and "iguide-agent/x" in n for n in got["notes"])


@kernel
def test_a_sandbox_kernel_is_not_elsewhere(monkeypatch):
    """The first version compared a channel's transport name ("local-unsafe", "docker") with
    "sandbox", so every sandbox kernel after the first call skipped its installs and said it ran
    on the hub (caught by the full suite, stage 193.3)."""
    from agent_runtime.plugins.packages.notebook import kernel_tools

    calls = []
    real = kernel_tools._install
    monkeypatch.setattr(kernel_tools, "_install", lambda *a, **k: calls.append(1) or real(*a, **k))
    t = {x.name: x for x in nbp.make_notebook_tools(SESSION, None, executor=LocalSubprocessExecutor())}
    t["notebook_edit"].invoke({"path": "a.ipynb", "action": "insert", "source": "6 * 7"})
    for _ in range(2):
        got = json.loads(t["notebook_execute"].invoke({"path": "a.ipynb", "cells": "0"}))
        assert got["ok"] and not any("runs on the" in n for n in got.get("notes", [])), got
    assert len(calls) == 2, "the sandbox install step runs on every call, the kernel's first and later"
    assert not live_kernels.elsewhere(live_kernels.get(session_workspace_dir(SESSION), "a.ipynb"))


# --- a real hub, opted in ---------------------------------------------------------------------

REAL = {k: os.environ.get(f"AGENT_TEST_JUPYTERHUB_{k}", "") for k in ("URL", "USER", "TOKEN")}


@pytest.mark.integration
@pytest.mark.skipif(not all(REAL.values()), reason="set AGENT_TEST_JUPYTERHUB_URL, _USER and _TOKEN")
def test_the_notebook_tools_on_a_real_hub(monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv(live_kernels.BACKEND_ENV, "hub")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", REAL["URL"])
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_USER", REAL["USER"])
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_TOKEN", REAL["TOKEN"])
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    t = {x.name: x for x in nbp.make_notebook_tools(SESSION, None, executor=LocalSubprocessExecutor())}

    def call(name, **a):
        return json.loads(t[name].invoke(a))

    for src in ["x = 21", "x * 2", "import time\ntime.sleep(60)", "x"]:
        call("notebook_edit", path="a.ipynb", action="insert", source=src)
    assert call("notebook_execute", path="a.ipynb", cells="0")["kernel"]["backend"] == "hub"
    assert call("notebook_execute", path="a.ipynb", cells="1")["ran"][0]["outputs"][0]["text"] == "42"
    slow = call("notebook_execute", path="a.ipynb", cells="2", timeout_seconds=10)
    assert any("interrupted" in n for n in slow["notes"]), slow
    assert call("notebook_execute", path="a.ipynb", cells="3")["ran"][0]["outputs"][0]["text"] == "21"
    turn, t0 = turn_control.begin(None), time.monotonic()
    threading.Timer(3, turn_control.request_cancel, [turn.id, None]).start()
    with turn_control.bound(turn):
        stopped = call("notebook_execute", path="a.ipynb", cells="2")
    assert stopped["error"]["ename"] == "Stopped" and time.monotonic() - t0 < 12, stopped
    assert call("notebook_execute", path="a.ipynb", cells="3")["ran"][0]["outputs"][0]["text"] == "21"
    t0 = time.monotonic()
    assert "restarted" in call("notebook_kernel", path="a.ipynb", action="restart")["note"]
    assert time.monotonic() - t0 < 30
    assert call("notebook_execute", path="a.ipynb", cells="3")["error"]["ename"] == "NameError"
    assert call("notebook_kernel", path="a.ipynb", action="shutdown")["kernel"] == {"state": "none"}
