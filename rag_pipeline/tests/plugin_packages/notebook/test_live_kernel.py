"""Live notebook kernels (stage 210): ``notebook_execute`` and ``notebook_kernel`` on a real IPython
kernel in the sandbox, the ``notebook`` stream event the page's pane draws, the panel actions it
runs, and the container and service a deployed kernel lives in.

The kernel tests run a real ``ipykernel`` on the local backend (``LocalSubprocessExecutor``: no
Docker here) through ``agent_runtime/kernel_bridge.py``, exactly as the sandbox runs it, and skip
when ipykernel is not installed. The Docker and service tests check what would be started, with
the process stubbed where it is used."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from agent_runtime import file_store, identity, live_kernels, plugins, turn_control
from agent_runtime.code_execution import (DisabledExecutor, DockerCodeExecutor, LocalSubprocessExecutor,
                                          session_workspace_dir)
from agent_runtime.plugins.packages import notebook as nbp
from agent_runtime.plugins.packages.notebook import kernel_tools, live

SESSION = "conv-live"


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_PUBLIC_BASE_URL", "")
    user = identity.set_user(identity.User(id="alice", role=4))
    session = file_store.set_session(SESSION)
    yield tmp_path
    live_kernels.shutdown_all()
    file_store.reset_session(session)
    identity.reset_user(user)


def tools(executor=None):
    return {t.name: t for t in nbp.make_notebook_tools(SESSION, None,
                                                       executor=executor or LocalSubprocessExecutor())}


def call(tool, **args):
    return json.loads(tool.invoke(args))


def build(t, sources):
    for src in sources:
        assert call(t["notebook_edit"], path="a.ipynb", action="insert", source=src)["ok"]


kernel = pytest.mark.skipif(not __import__("importlib").util.find_spec("ipykernel"),
                            reason="ipykernel is not installed")


@kernel
def test_cells_run_one_call_at_a_time_and_keep_their_state():
    t = tools()
    build(t, ["x = 21", "x * 2", "%time y = 1\nprint('y is', y)", "!echo from-shell",
              "open('out.csv', 'w').write('a,b\\n1,2\\n')"])
    first = call(t["notebook_execute"], path="a.ipynb", cells="0")
    assert first["ok"] and first["new_kernel"] and first["kernel"]["state"] == "running"
    again = call(t["notebook_execute"], path="a.ipynb", cells="1")
    assert again["ran"][0]["outputs"][0]["text"] == "42", "x from the earlier call is still defined"
    assert again["ran"][0]["execution_count"] == 2 and "new_kernel" not in again
    rest = call(t["notebook_execute"], path="a.ipynb", cells="2-4")
    texts = [o.get("text", "") for c in rest["ran"] for o in c["outputs"]]
    assert any("Wall time" in x for x in texts), "an IPython magic runs, unlike notebook_run's runner"
    assert any("from-shell" in x for x in texts), "and a shell line"
    assert [f["filename"] for f in rest["files"]] == ["out.csv"], "a file a cell wrote is offered"
    assert rest["files"][0]["download_url"].endswith(f"/{rest['files'][0]['file_id']}/download")
    saved = nbp.load(session_workspace_dir(SESSION) / "a.ipynb")
    assert saved["cells"][1]["execution_count"] == 2 and saved["cells"][1]["outputs"]


@kernel
def test_a_kernel_works_in_its_own_copy_of_the_working_directory():
    """Stage 360: the conversation's folder is the host's alone, and both have the same files at
    every call."""
    t = tools()
    ws = session_workspace_dir(SESSION).resolve()
    (ws / "given.csv").write_text("from an upload")
    build(t, ["import os\nprint(os.getcwd(), open('given.csv').read(), sep='|')",
              "open('made.csv', 'w').write('x')\nos.remove('given.csv')",
              "print(sorted(p for p in os.listdir() if p.endswith('.csv')), open('late.csv').read())"])
    own, given = "".join(call(t["notebook_execute"], path="a.ipynb", cells="0")["ran"][0]["outputs"][0]["text"]).split("|")
    own = Path(own)
    assert given.strip() == "from an upload"
    assert own != ws and own.parent == ws.parent
    got = call(t["notebook_execute"], path="a.ipynb", cells="1")
    assert [f["filename"] for f in got["files"]] == ["made.csv"]
    assert (ws / "made.csv").exists() and not (ws / "given.csv").exists()
    (ws / "late.csv").write_text("from another tool")
    got = call(t["notebook_execute"], path="a.ipynb", cells="2")
    assert got["ran"][0]["outputs"][0]["text"].strip() == "['late.csv', 'made.csv'] from another tool"
    assert "notes" not in got
    call(t["notebook_kernel"], path="a.ipynb", action="shutdown")
    assert not own.exists() and (ws / "made.csv").exists()


@kernel
def test_what_a_cell_wrote_before_its_kernel_died_is_kept():
    t = tools()
    build(t, ["open('last.csv', 'w').write('x')\nimport os, time\nos.kill(os.getpid(), 9)\ntime.sleep(60)"])
    got = call(t["notebook_execute"], path="a.ipynb", cells="0")
    assert got["error"]["ename"] == "KernelDied" and got["kernel"] == {"state": "none"}
    assert [f["filename"] for f in got["files"]] == ["last.csv"]
    ws = session_workspace_dir(SESSION)
    assert (ws / "last.csv").exists()
    assert [p.name for p in ws.parent.glob("agentws_kernel_*")] == [], "and its folder is gone with it"


@kernel
def test_a_file_that_was_not_carried_over_is_named(monkeypatch):
    t = tools()
    build(t, ["1"])
    monkeypatch.setattr(live_kernels.KernelFolder, "exchange", lambda self, last=False: {"big.tif"})
    got = call(t["notebook_execute"], path="a.ipynb", cells="0")
    assert got["ok"] and any("could not be copied" in n and "big.tif" in n for n in got["notes"])


@kernel
def test_a_new_kernel_says_the_earlier_cells_have_not_run_in_it():
    t = tools()
    build(t, ["z = 5", "z + 1"])
    got = call(t["notebook_execute"], path="a.ipynb", cells="1")
    assert got["error"]["ename"] == "NameError"
    assert any("new kernel" in n and "cells 0..0" in n for n in got["notes"])


@kernel
def test_a_name_error_after_a_restart_names_the_cells_that_have_not_run():
    """Stage 210.3: the prototype ran cell 3 of a kernel that had not run cells 1 and 2, and the
    pane showed a bare NameError. A kernel that was not new said nothing about why."""
    t = tools()
    build(t, ["a = 1"])
    assert call(t["notebook_edit"], path="a.ipynb", action="insert", source="# Notes", cell_type="markdown")["ok"]
    build(t, ["b = a + 1", "b * 10"])
    assert call(t["notebook_execute"], path="a.ipynb", cells="0-2")["ok"]
    call(t["notebook_kernel"], path="a.ipynb", action="restart")
    got = call(t["notebook_execute"], path="a.ipynb", cells="3")
    assert got["error"]["ename"] == "NameError" and "new_kernel" not in got
    hint = got["error"]["hint"]
    assert hint == got["notes"][0], "the pane shows the first notes"
    assert "cell 4 (index 3)" in hint and "1 (index 0), 3 (index 2)" in hint, hint
    assert "2 (index 1)" not in hint, "a markdown cell is not run"
    # Cells that did run in this kernel are not named; a NameError of the cell's own is not hinted.
    assert call(t["notebook_execute"], path="a.ipynb", cells="0")["ok"]
    got = call(t["notebook_execute"], path="a.ipynb", cells="3")
    assert "1 (index 0)" not in got["error"]["hint"] and "3 (index 2)" in got["error"]["hint"]
    assert call(t["notebook_execute"], path="a.ipynb", cells="2-3")["ok"]
    assert call(t["notebook_edit"], path="a.ipynb", action="insert", source="undefined_name")["ok"]
    got = call(t["notebook_execute"], path="a.ipynb", cells="4")
    assert got["error"]["ename"] == "NameError" and "hint" not in got["error"]


@kernel
def test_a_cell_past_its_time_is_interrupted_and_the_kernel_keeps_its_state():
    t = tools()
    build(t, ["keep = 7", "import time\nopen('so_far.csv', 'w').write('x')\ntime.sleep(120)", "keep"])
    assert call(t["notebook_execute"], path="a.ipynb", cells="0")["ok"]
    got = call(t["notebook_execute"], path="a.ipynb", cells="1", timeout_seconds=10)
    assert got["timed_out"]["cell"] == 1 and any("interrupted" in n for n in got["notes"])
    assert [f["filename"] for f in got["files"]] == ["so_far.csv"], "what it wrote until then is kept"
    assert call(t["notebook_execute"], path="a.ipynb", cells="2")["ran"][0]["outputs"][0]["text"] == "7"


@kernel
def test_a_kernel_that_does_not_come_back_is_ended_and_the_next_call_has_a_new_one(monkeypatch):
    monkeypatch.setattr(kernel_tools, "_settle", lambda _kernel: "dead")
    t = tools()
    build(t, ["import time; time.sleep(30)", "1"])
    got = call(t["notebook_execute"], path="a.ipynb", cells="0", timeout_seconds=10)
    assert got["timed_out"] and got["kernel"] == {"state": "none"}, got["kernel"]
    assert call(t["notebook_execute"], path="a.ipynb", cells="1")["new_kernel"]


@kernel
def test_stop_interrupts_the_cell_and_the_kernel_keeps_its_state():
    t = tools()
    build(t, ["keep = 7", "import time\nopen('so_far.csv', 'w').write('x')\ntime.sleep(120)", "keep"])
    turn, kernels = turn_control.begin(None), session_workspace_dir(SESSION).parent

    def stop_once_the_cell_runs():
        for _ in range(1200):
            if any(kernels.glob("agentws_kernel_*/so_far.csv")):
                break
            time.sleep(0.05)
        turn_control.request_cancel(turn.id, None)

    threading.Thread(target=stop_once_the_cell_runs, daemon=True).start()
    with turn_control.bound(turn):
        got = call(t["notebook_execute"], path="a.ipynb", cells="")
        assert got["error"] == {"cell": 1, "ename": "Stopped", "evalue": turn_control.STOPPED}
        assert not got["ok"] and "timed_out" not in got and [r["index"] for r in got["ran"]] == [0, 1]
        assert [f["filename"] for f in got["files"]] == ["so_far.csv"]
        assert any("kept its other state" in n for n in got["notes"])
        assert call(t["notebook_edit"], path="a.ipynb", action="insert", source="keep = 8")["ok"]
        call(t["notebook_execute"], path="a.ipynb", cells="3")      # what the stopped turn still asks for
    turn_control.end(turn)
    assert call(t["notebook_execute"], path="a.ipynb", cells="2")["ran"][0]["outputs"][0]["text"] == "7"


@kernel
def test_a_cell_that_prints_without_end_is_stopped_and_the_kernel_keeps_its_state(monkeypatch):
    monkeypatch.setattr(kernel_tools.protocol, "MAX_OUTPUT", 2_000_000)
    t = tools()
    build(t, ["kept = 5", "import time\nwhile True:\n    print('x' * 10_000)\n    time.sleep(0.001)", "kept"])
    call(t["notebook_execute"], path="a.ipynb", cells="0")
    got = call(t["notebook_execute"], path="a.ipynb", cells="1")
    assert got["error"]["ename"] == "TooMuchOutput" and "passed 2 MB" in got["error"]["evalue"]
    assert "timed_out" not in got and any("interrupted" in n for n in got["notes"]), got["notes"]
    assert (session_workspace_dir(SESSION) / "a.ipynb").stat().st_size < 200_000, "its beginning is kept"
    assert call(t["notebook_execute"], path="a.ipynb", cells="2")["ran"][0]["outputs"][0]["text"] == "5"


@kernel
def test_one_output_that_is_too_large_is_left_out_and_said():
    t = tools()
    build(t, ["class Page:\n    def _repr_html_(self): return 'h' * 26_000_000\nPage()", "'after'"])
    got = call(t["notebook_execute"], path="a.ipynb")
    assert got["ok"], got
    assert "an output of 26 MB was left out" in str(got["ran"][0]["outputs"])
    assert "after" in str(got["ran"][1]["outputs"])


@kernel
def test_a_cell_that_writes_too_much_ends_its_kernel_and_says_why(monkeypatch):
    from agent_runtime import code_execution

    monkeypatch.setattr(code_execution, "MAX_WORK_MB", 5)
    monkeypatch.setattr(live_kernels, "LOOK_S", 0.2)
    monkeypatch.setattr(live_kernels, "_reaper", None)
    t = tools()
    build(t, ["import time\nout = open('big.bin', 'wb')\nfor i in range(300):\n    out.write(b'0' * 100_000)\n"
              "    out.flush()\n    time.sleep(0.02)", "1"])
    got = call(t["notebook_execute"], path="a.ipynb", cells="0")
    assert got["error"]["ename"] == "KernelDied" and "may hold 5 MB" in got["error"]["evalue"], got
    assert got["kernel"] == {"state": "none"}
    assert not (session_workspace_dir(SESSION) / "big.bin").exists()
    assert call(t["notebook_execute"], path="a.ipynb", cells="1")["ok"]


@kernel
def test_the_next_call_says_why_the_kernel_is_gone():
    t = tools()
    build(t, ["x = 1", "x"])
    call(t["notebook_execute"], path="a.ipynb", cells="0")
    assert live_kernels.reap(time.monotonic() + 3600) == ["a.ipynb"]
    got = call(t["notebook_execute"], path="a.ipynb", cells="1")
    assert any("shut down: nobody used it for 30 minutes. Its variables are gone" in n for n in got["notes"]), got


@kernel
def test_restart_and_shutdown():
    t = tools()
    build(t, ["v = 1", "v"])
    call(t["notebook_execute"], path="a.ipynb", cells="0")
    assert "restarted" in call(t["notebook_kernel"], path="a.ipynb", action="restart")["note"]
    assert call(t["notebook_execute"], path="a.ipynb", cells="1")["error"]["ename"] == "NameError"
    assert "a.ipynb" in call(t["notebook_kernel"], action="status")["kernels"]
    assert call(t["notebook_kernel"], path="a.ipynb", action="shutdown")["kernel"] == {"state": "none"}
    assert live_kernels.kernels_in(session_workspace_dir(SESSION)) == {}


def test_a_sandbox_that_cannot_hold_a_kernel_names_notebook_run():
    t = tools(DisabledExecutor("docker backend unavailable"))
    build(t, ["1"])
    got = call(t["notebook_execute"], path="a.ipynb", cells="0")
    assert got["ok"] is False and "notebook_run" in got["error"]


def test_a_pip_line_is_the_hosts_to_install_not_the_kernels():
    assert kernel_tools._for_kernel("!pip install rich\nimport rich") == \
        "# !pip install rich  (installed by the host before this cell)\nimport rich"


def test_idle_kernels_are_reaped(monkeypatch):
    class Chan(live_kernels.KernelChannel):
        closed = False

        def close(self):
            Chan.closed = True

    k = live_kernels.LiveKernel(key=("/w", "a.ipynb"), channel=Chan())
    live_kernels._KERNELS[k.key] = k
    monkeypatch.setenv(live_kernels.IDLE_ENV, "60")
    assert live_kernels.reap(now=k.last_used + 61) == ["a.ipynb"] and Chan.closed


# --- the container -------------------------------------------------------------------------------

def test_the_docker_kernel_keeps_the_run_posture_and_mounts_its_folder(tmp_path):
    ws, deps = tmp_path / "agentws_kernel_x", tmp_path / "agentws_x" / ".deps"
    argv = DockerCodeExecutor(image="img").build_kernel_argv(ws, "agentkernel_1", "SRC", "sub", deps)
    assert argv[:4] == ["docker", "run", "-i", "--rm"]
    for flag in (["--network", "none"], ["--read-only"], ["--cap-drop", "ALL"]):
        i = argv.index(flag[0])
        assert argv[i:i + len(flag)] == flag
    assert f"{ws}:/work:rw" in argv and f"{deps}:/work/.deps:ro" in argv
    assert "MPLBACKEND=module://matplotlib_inline.backend_inline" in argv, \
        "the image's Agg backend would hide every figure from the kernel"
    assert argv[-5:] == ["img", "python", "-c", "SRC", "/work/sub"]


def test_the_service_starts_a_kernel_only_in_a_workspace_under_its_root(tmp_path, monkeypatch):
    from gateway.code_exec import server

    root = tmp_path / "work"
    ws = root / "agentws_conv_1"
    ws.mkdir(parents=True)
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(root))
    started = {}

    class Proc:
        def __init__(self, argv, container):
            started["argv"] = argv
            assert container == argv[argv.index("--name") + 1], "ended by its name where it does not end by itself"

        def alive(self):
            return True

        def read_lines(self, wait):
            return ['{"bridge": "ready"}'], False

        def close(self):
            started["closed"] = True

    monkeypatch.setattr(live_kernels, "PipeProcess", Proc)
    monkeypatch.setattr(server, "_executor", DockerCodeExecutor(image="img"))
    got = json.loads(server.start_kernel(None, {"workspace": str(ws)}).body)
    assert started["argv"][2] == "-i" and f"{ws.resolve()}:/work:rw" in started["argv"]

    class Req:
        path_params = {"id": got["id"]}
        query_params = {"wait": "0"}

    assert json.loads(server.recv_kernel(Req(), {}).body) == {"lines": ['{"bridge": "ready"}'], "ended": False}
    server.delete_kernel(Req(), {})
    assert started["closed"]
    for bad in (str(tmp_path), str(root / "elsewhere"), str(root / "agentexec_1")):
        with pytest.raises(server.Refused):
            server.start_kernel(None, {"workspace": bad})
    with pytest.raises(server.Refused):
        server.start_kernel(None, {"workspace": str(ws), "cwd": "../up"})


# --- the page --------------------------------------------------------------------------------------

def test_each_notebook_call_sends_the_notebook_to_the_page(monkeypatch):
    t = tools()
    build(t, ["1 + 1"])
    sent = []
    monkeypatch.setattr("agent_runtime.streaming_trace.emit_trace_event", lambda e, d: sent.append((e, d)))
    ctx = plugins.TurnContext(peer="analyze", thread_id="t")
    monkeypatch.setattr(ctx, "child_thread", lambda role: SESSION)
    live.after_tool({"name": "notebook_edit"}, {"content": json.dumps({"ok": True, "path": "a.ipynb"})}, ctx)
    (event, payload), = sent
    assert event == "notebook" and payload["path"] == "a.ipynb"
    assert payload["notebook"]["cells"][0]["source"] == ["1 + 1"] and payload["kernel"] == {"state": "none"}
    sent.clear()
    live.after_tool({"name": "execute_code"}, {"content": json.dumps({"path": "a.ipynb"})}, ctx)
    monkeypatch.setattr("agent_runtime.client_profile.chat_only", lambda: True)
    live.after_tool({"name": "notebook_edit"}, {"content": json.dumps({"ok": True, "path": "a.ipynb"})}, ctx)
    assert sent == [], "another tool, or a chat-only client, gets nothing"
    assert "notebook" in plugins.registry().stream_events()


def test_images_past_the_budget_stay_in_the_file(monkeypatch):
    monkeypatch.setattr(live, "IMAGE_BUDGET", 10)
    nb = {"cells": [{"cell_type": "code", "outputs": [{"output_type": "display_data",
                                                      "data": {"image/png": "A" * 40}}]}]}
    out = live._bounded(nb)["cells"][0]["outputs"][0]["data"]
    assert "image/png" not in out and "left out of the live view" in out["text/plain"]
    assert nb["cells"][0]["outputs"][0]["data"]["image/png"], "the notebook itself is untouched"
