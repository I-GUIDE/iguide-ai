"""A project in the user's JupyterHub home, worked on in place (stage 193.8): read, write and edit
its files there, run a command in its folder (asked first), and choose the kernel a notebook starts.

Offline against a fake hub. Against a hub with ``jupyterhub-jwtauthenticator-v2``, opt in with
``AGENT_TEST_JUPYTERHUB_JWT_URL`` and ``_SECRET``, as test_hub_auth does."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time

import pytest

from agent_runtime import file_store, identity, live_kernels, turn_control
from agent_runtime.code_execution import session_workspace_dir
from agent_runtime.plugins.packages import notebook as nbp
from agent_runtime.plugins.packages import platform_jupyter as pj
from agent_runtime.plugins.packages.platform_jupyter import hub_auth, hub_files, hub_kernel, hub_project
from agent_runtime.plugins.packages.platform_jupyter.hub import HubError

SESSION = "conv-hubproject"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", "http://127.0.0.1:8010")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_USER", "alice")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_TOKEN", "tok")
    monkeypatch.delenv("AGENT_PLATFORM_JUPYTER_AUTH", raising=False)
    monkeypatch.setenv(live_kernels.BACKEND_ENV, "hub")
    session = file_store.set_session(SESSION)
    yield tmp_path
    file_store.reset_session(session)


class FakeHub:
    """The calls hub_project makes, over a dict of paths (bytes for a file, "dir" for a folder)."""

    url = "http://127.0.0.1:8010"

    def __init__(self, files):
        self.files, self.calls, self.stamp = files, [], 0
        self.modified = {p: "2026-12-05T01:00:00" for p in files}
        self.checkpoints_of = {}

    def ensure_server(self, *a):
        return "/user/alice/"

    def stat(self, path):
        if path not in self.files:
            raise HubError(f"there is no {path!r} on the hub")
        item = self.files[path]
        kind = "directory" if item == "dir" else "notebook" if path.endswith(".ipynb") else "file"
        return {"type": kind, "size": None if kind == "directory" else len(item), "last_modified": self.modified[path]}

    def read_file(self, path):
        return self.files[path]

    # Stage 335: the transfers stream; a fake moves the bytes through put_file/read_file.
    def put_path(self, path, source):
        from pathlib import Path
        data = Path(source).read_bytes()
        self.put_file(path, data)
        return len(data)

    def download(self, path, dest):
        from pathlib import Path
        data = self.read_file(path)
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(data)
        return len(data)

    def _touch(self, path):
        self.stamp += 1
        self.modified[path] = f"2026-12-05T02:00:{self.stamp:02d}"

    def put_file(self, path, data):
        self.calls.append(("put", path))
        self.files[path] = data
        self._touch(path)

    def make_dir(self, path):
        self.calls.append(("mkdir", path))
        self.files[path] = "dir"
        self._touch(path)

    def create_checkpoint(self, path):
        self.calls.append(("checkpoint", path))
        self.checkpoints_of[path] = self.files[path]
        return {"id": "checkpoint"}

    def kernel_specs(self):
        return [{"name": "iguide", "display_name": "iguide", "language": "python"},
                {"name": "ir", "display_name": "R", "language": "R"},
                {"name": "python3", "display_name": "Python 3", "language": "python", "default": True}]

    def start_session(self, path, kernel):
        self.calls.append(("session", path, kernel))
        return "sess", "kern"

    def connect(self, kernel_id, session=""):
        return type("WS", (), {"close": lambda self: None})()

    def end_session(self, session_id):
        self.calls.append(("end", session_id))


def tools(fake):
    made = hub_files.tools(SESSION, hub_factory=lambda url, user, token: fake)
    return {t.name: t for t in made}


def call(t, tool, **args):
    return json.loads(t[tool].invoke(args))


FILES = {"proj": "dir", "proj/main.py": b"x = 1\nprint(x)\n", "proj/data.bin": b"\xff\xfe\x00",
         "proj/nb.ipynb": b"{}"}


def test_a_file_is_read_in_place_with_numbered_lines_and_a_range():
    t = tools(FakeHub(dict(FILES)))
    got = call(t, "hub_read", path="proj/main.py")
    assert got["ok"] and got["lines"] == 2 and got["text"] == "    1  x = 1\n    2  print(x)"
    assert call(t, "hub_read", path="proj/main.py", offset=2, limit=1)["text"] == "    2  print(x)"
    assert "not UTF-8" in call(t, "hub_read", path="proj/data.bin")["error"]
    assert "is a notebook" in call(t, "hub_read", path="proj/nb.ipynb")["error"]
    assert "leaves the home folder" in call(t, "hub_read", path="../etc/passwd")["error"]


def test_a_write_makes_its_folders_and_keeps_the_version_before_as_the_restore_point():
    fake = FakeHub(dict(FILES))
    t = tools(fake)
    new = call(t, "hub_write", path="proj/src/util.py", content="def f():\n    return 2\n")
    assert new["ok"] and not new["replaced"] and fake.files["proj/src/util.py"] == b"def f():\n    return 2\n"
    assert ("mkdir", "proj/src") in fake.calls
    again = call(t, "hub_write", path="proj/main.py", content="x = 3\n")
    assert again["replaced"] and again["restore_point"] and fake.checkpoints_of["proj/main.py"] == b"x = 1\nprint(x)\n"
    assert "notebook tools" in call(t, "hub_write", path="proj/a.ipynb", content="{}")["error"]


def test_an_edit_replaces_one_exact_snippet_and_refuses_an_ambiguous_one():
    fake = FakeHub(dict(FILES, **{"proj/twice.py": b"a = 1\na = 1\n"}))
    t = tools(fake)
    got = call(t, "hub_edit", path="proj/main.py", old_text="x = 1", new_text="x = 41 + 1")
    assert got["ok"] and fake.files["proj/main.py"] == b"x = 41 + 1\nprint(x)\n"
    assert ("checkpoint", "proj/main.py") in fake.calls
    assert "2 times" in call(t, "hub_edit", path="proj/twice.py", old_text="a = 1", new_text="b")["error"]
    assert call(t, "hub_edit", path="proj/twice.py", old_text="a = 1", new_text="b = 2", replace_all=True)["replaced"] == 2
    assert "is not in" in call(t, "hub_edit", path="proj/main.py", old_text="nope", new_text="")["error"]


def test_an_edit_is_refused_when_the_file_changed_on_the_hub_meanwhile(monkeypatch):
    fake = FakeHub(dict(FILES))
    real_read = fake.read_file

    def someone_saves_in_lab(path):
        data = real_read(path)
        fake._touch(path)                 # JupyterLab saved it between the read and the write
        return data

    fake.read_file = someone_saves_in_lab
    got = call(tools(fake), "hub_edit", path="proj/main.py", old_text="x = 1", new_text="x = 2")
    assert not got["ok"] and "changed on the hub" in got["error"]
    assert fake.files["proj/main.py"] == b"x = 1\nprint(x)\n"


def test_a_command_runs_in_its_folder_on_a_kernel_started_for_it_and_ended(monkeypatch):
    fake = FakeHub(dict(FILES))
    seen = {}

    def fake_execute(ws, code, session, timeout_s, **kw):
        seen.update(code=code, kw=kw)
        r = {"exit": 0, "timed_out": False, "cwd": "/home/alice/proj", "stdout": "42\n", "stderr": "", "cut": [False, False]}
        return {"outputs": [], "status": "ok", "timed_out": False,
                "user_expressions": {"r": {"status": "ok", "data": {"text/plain": repr(r)}}}}

    monkeypatch.setattr(hub_project, "execute", fake_execute)
    got = call(tools(fake), "hub_shell", command="python main.py", cwd="proj", timeout_seconds=5)
    assert got["ok"] and got["exit"] == 0 and got["stdout"] == "42\n" and got["cwd"] == "proj"
    assert ("session", f"proj/{hub_project.SHELL_NOTEBOOK}", "python3") in fake.calls
    assert ("end", "sess") in fake.calls, "the kernel started for the command is ended"
    assert "'python main.py'" in seen["code"] and "start_new_session=True" in seen["code"]
    assert "communicate(timeout=5)" in seen["code"] and seen["kw"]["silent"]
    assert "is a file, not a folder" in call(tools(fake), "hub_shell", command="ls", cwd="proj/main.py")["error"]


def test_stop_ends_the_command_before_its_kernel():
    """The command has a process group of its own, so it would go on after the kernel has ended."""
    fake, turn = FakeHub(dict(FILES)), turn_control.begin(None)

    class Kernel:
        frames = []

        def send(self, raw):
            msg = json.loads(raw)
            if "python long.py" in msg["content"]["code"]:
                fake.calls.append("command")
                turn_control.request_cancel(turn.id, None)      # pressed while it runs
                return
            self.frames = [json.dumps({"header": {"msg_type": kind}, "parent_header": msg["header"], "content": content})
                           for kind, content in (("execute_reply", {"status": "ok"}), ("status", {"execution_state": "idle"}))]

        def recv(self, timeout=None):
            if not self.frames:
                raise TimeoutError
            return self.frames.pop(0)

        def close(self):
            fake.calls.append("closed")

    fake.connect = lambda *a: Kernel()
    fake.interrupt = lambda kernel_id: fake.calls.append(("interrupt", kernel_id))
    with turn_control.bound(turn):
        got = call(tools(fake), "hub_shell", command="python long.py")
        assert not got["ok"] and turn_control.STOPPED in got["error"]
        assert fake.calls[1:] == ["command", ("interrupt", "kern"), "closed", ("end", "sess")]
        fake.calls.clear()
        call(tools(fake), "hub_shell", command="python long.py")
        assert "command" not in fake.calls, "nor does a stopped turn start another"
    turn_control.end(turn)


def test_an_interrupt_kills_what_the_command_started(tmp_path):
    beat = tmp_path / "beat"
    code = hub_project._shell_code(f"(while true; do echo x >> '{beat}'; sleep 0.05; done) & wait", 60)
    # As a kernel does: whoever starts the tests may have it ignored, as a script's background job has.
    listens = "import signal; signal.signal(signal.SIGINT, signal.default_int_handler)\n"
    kernel = subprocess.Popen([sys.executable, "-c", listens + code], stderr=subprocess.DEVNULL)
    _runs(beat)
    kernel.send_signal(signal.SIGINT)
    assert kernel.wait(20) != 0
    assert _ended(beat)


def _runs(beat):
    for _ in range(400):
        if beat.exists() and beat.stat().st_size > 4:
            return
        time.sleep(0.05)
    raise AssertionError("the command did not start")


def _ended(beat):
    size = beat.stat().st_size
    time.sleep(0.6)
    return beat.stat().st_size == size


def test_a_command_runs_in_the_kernel_it_names_with_that_kernels_python_first(monkeypatch):
    # Live 2026-12-09, prototype: a notebook on the hub's `iguide` kernel failed on an osmnx call,
    # and the agent asked to run hub_shell probes of osmnx's signatures again and again. Each ran
    # in the hub's default python3 kernel, a different conda environment (Python 3.8.12) from
    # the one the notebook's cells import from, so what the shell said and what the notebook did
    # never agreed (stage 326).
    fake = FakeHub(dict(FILES))
    seen = {}

    def fake_execute(ws, code, session, timeout_s, **kw):
        seen["code"] = code
        r = {"exit": 0, "timed_out": False, "cwd": "/home/alice", "stdout": "2.0.1\n", "stderr": "",
             "cut": [False, False], "python": "/cvmfs/iguide/bin/python"}
        return {"outputs": [], "status": "ok", "timed_out": False,
                "user_expressions": {"r": {"status": "ok", "data": {"text/plain": repr(r)}}}}

    monkeypatch.setattr(hub_project, "execute", fake_execute)
    t = tools(fake)
    got = call(t, "hub_shell", command="python -c 'import osmnx; print(osmnx.__version__)'", kernel="iguide")
    assert ("session", hub_project.SHELL_NOTEBOOK, "iguide") in fake.calls
    assert got["kernel"] == "iguide" and got["python"] == "/cvmfs/iguide/bin/python" and "'iguide'" in got["where"]
    assert "dirname(_iguide_y.executable)" in seen["code"] and "env=_iguide_e" in seen["code"], \
        "`python` and `pip` in the command are the kernel's own"
    assert call(t, "hub_shell", command="ls")["kernel"] == "python3", "no kernel named: the hub's python3, as before"
    assert "no kernel 'geo'" in call(t, "hub_shell", command="ls", kernel="geo")["error"]
    assert "'iguide'" in call(t, "hub_shell", command="ls", kernel="geo")["error"], "the error names the choices"
    assert "not a Python kernel" in call(t, "hub_shell", command="ls", kernel="ir")["error"]


def test_the_question_names_the_environment_the_command_runs_in():
    from agent_runtime.plugins.host import Decision

    named = pj.PLUGIN.before_tool({"name": "hub_shell", "args": {"command": "pip list", "kernel": "iguide"}}, None)
    assert isinstance(named, Decision) and "the environment of the kernel `iguide`" in named.reason
    plain = pj.PLUGIN.before_tool({"name": "hub_shell", "args": {"command": "pip list"}}, None)
    assert "the hub's default Python environment" in plain.reason


def test_every_command_asks_the_user_and_names_the_command_and_folder():
    from agent_runtime.plugins.host import Decision

    d = pj.PLUGIN.before_tool({"name": "hub_shell", "args": {"command": "rm -rf build", "cwd": "proj"}}, None)
    assert isinstance(d, Decision) and d.verdict == "ask"
    assert "```sh\nrm -rf build\n```" in d.reason and "in `proj`, with" in d.reason and "as you" in d.reason
    # All of a long one, where a card used to stop after 600 characters (stage 363).
    long = "\n".join(f"echo {i} >> notes.txt" for i in range(200)) + "\nrm -rf build"
    assert long in pj.PLUGIN.before_tool({"name": "hub_shell", "args": {"command": long}}, None).reason
    assert pj.PLUGIN.before_tool({"name": "hub_read", "args": {"path": "proj/main.py"}}, None) is None
    assert pj.PLUGIN.before_tool({"name": "hub_edit", "args": {"path": "proj/main.py"}}, None) is None, \
        "an edit keeps a restore point instead of asking"


def test_a_notebook_starts_the_kernel_it_names_and_the_selector_sets_it():
    fake = FakeHub(dict(FILES))
    t = tools(fake)
    ws = session_workspace_dir(SESSION)
    nb_path = ws / "analysis.ipynb"
    nbp.save(nb_path, dict(nbp.EMPTY, cells=[]))
    assert hub_kernel.notebook_kernel(nb_path) == "python3"
    listed = call(t, "hub_kernels", path="analysis.ipynb")
    assert [k["name"] for k in listed["kernels"]] == ["iguide", "ir", "python3"] and listed["kernel"] == "python3"
    got = call(t, "hub_kernels", path="analysis.ipynb", name="ir")
    assert got["kernel"] == "ir" and "now starts R" in got["note"]
    assert nbp.load(nb_path)["metadata"]["kernelspec"] == {"name": "ir", "display_name": "R", "language": "R"}
    assert hub_kernel.notebook_kernel(nb_path) == "ir"
    assert "has no kernel 'julia'" in call(t, "hub_kernels", path="analysis.ipynb", name="julia")["error"]


def test_the_selector_is_bound_only_where_notebooks_run_on_the_hub(monkeypatch):
    names = {t.name for t in hub_files.tools(SESSION)}
    assert {"hub_read", "hub_write", "hub_edit", "hub_shell", "hub_kernels"} <= names
    monkeypatch.setenv(live_kernels.BACKEND_ENV, "sandbox")
    names = {t.name for t in hub_files.tools(SESSION)}
    assert "hub_kernels" not in names and "hub_shell" in names


REAL = {k: os.environ.get(f"AGENT_TEST_JUPYTERHUB_JWT_{k}", "") for k in ("URL", "SECRET")}


@pytest.mark.integration
@pytest.mark.skipif(not all(REAL.values()), reason="set AGENT_TEST_JUPYTERHUB_JWT_URL and _SECRET")
def test_a_project_on_a_real_hub(monkeypatch):
    import jwt

    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", REAL["URL"])
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_AUTH", "jwt")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_JWT_COOKIE", "jwt-access-token")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    hub_auth.forget()
    platform_jwt = jwt.encode({"id": "u/4242", "role": 4, "username": "dora", "exp": int(time.time()) + 3600},
                              REAL["SECRET"], algorithm="HS256")
    token = identity.set_user(identity.User(id="u/4242", role=4, credential=platform_jwt))
    try:
        t = {x.name: x for x in hub_files.tools(SESSION)}
        assert call(t, "hub_write", path="proj193/main.py", content="from util import f\nprint(f())\n")["ok"]
        assert call(t, "hub_write", path="proj193/util.py", content="def f():\n    return 1\n")["ok"]
        assert call(t, "hub_edit", path="proj193/util.py", old_text="return 1", new_text="return 6 * 7")["ok"]
        ran = call(t, "hub_shell", command="python main.py && pwd && whoami", cwd="proj193", timeout_seconds=60)
        assert ran["ok"] and ran["stdout"].splitlines()[0] == "42" and ran["stdout"].splitlines()[1].endswith("/proj193"), ran
        late = call(t, "hub_shell", command="sleep 30", cwd="proj193", timeout_seconds=2)
        assert late["timed_out"] and late["exit"] is None
        turn = turn_control.begin(None)
        threading.Timer(4, turn_control.request_cancel, [turn.id, None]).start()
        with turn_control.bound(turn):
            stopped = call(t, "hub_shell", command="(while true; do echo x >> beat; sleep 0.1; done) & wait",
                           cwd="proj193", timeout_seconds=60)
        assert stopped == {"ok": False, "error": turn_control.STOPPED}, stopped
        size = "wc -c < beat; sleep 1; wc -c < beat"
        first, second = call(t, "hub_shell", command=size, cwd="proj193")["stdout"].split()
        assert int(first) == int(second) > 0, "what the command started is gone with it"
        failed = call(t, "hub_shell", command="python -c 'import sys; sys.exit(3)'", cwd="proj193")
        assert not failed["ok"] and failed["exit"] == 3
        assert {k["name"] for k in call(t, "hub_kernels")["kernels"]} >= {"python3"}
        assert call(t, "hub_read", path="proj193/util.py")["text"].endswith("return 6 * 7")
    finally:
        try:
            call({x.name: x for x in hub_files.tools(SESSION)}, "hub_shell", command="rm -rf proj193")
        finally:
            identity.reset_user(token)
            hub_auth.forget()
