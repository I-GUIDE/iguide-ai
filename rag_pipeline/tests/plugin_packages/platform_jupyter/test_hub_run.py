"""The agent's code on the user's JupyterHub: a run at a time, or all of a conversation's (stage 193.9).

Offline: the request field, the swap of execute_code for hub_run_code, what sends the agent there without
the user's choice (stage 368), the question each run asks, and what comes back, against a fake hub. Against a hub with ``jupyterhub-jwtauthenticator-v2``,
opt in with ``AGENT_TEST_JUPYTERHUB_JWT_URL`` and ``_SECRET``, as test_hub_auth does."""
from __future__ import annotations

import json
import os
import time

import pytest

from agent_runtime import file_store, identity
from agent_runtime.code_execution import session_workspace_dir
from agent_runtime.plugins.packages import platform_jupyter as pj
from agent_runtime.plugins.packages.platform_jupyter import hub_auth, hub_files, hub_kernel, hub_project, hub_run
from agent_runtime.plugins.packages.platform_jupyter.hub import HubError

SESSION = "conv-hubrun"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_PUBLIC_BASE_URL", "")
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", "http://127.0.0.1:8010")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_USER", "alice")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_TOKEN", "tok")
    monkeypatch.delenv("AGENT_PLATFORM_JUPYTER_AUTH", raising=False)
    session = file_store.set_session(SESSION)
    yield tmp_path
    file_store.reset_session(session)


def chosen(value=True):
    return pj.PLUGIN.bind_request(pj.PLUGIN.read_request({"codeOnHub": value}))


def test_only_the_users_toggle_chooses_the_hub():
    assert pj.PLUGIN.read_request({"codeOnHub": True}) == {"codeOnHub": True}
    assert pj.PLUGIN.read_request({"code_on_hub": True}) == {"codeOnHub": True}
    for v in ("true", 1, None, False):
        assert pj.PLUGIN.read_request({"codeOnHub": v}) == {}, v
    assert not hub_run.on()
    undo = chosen()
    try:
        assert hub_run.on()
    finally:
        undo()
    assert not hub_run.on(), "the choice is the turn's, gone when it ends"


def test_a_run_there_can_be_asked_for_and_while_chosen_it_takes_execute_codes_place():
    """The toggle was the only way to one, so code that needed a network could not be run (stage 368)."""
    names = ["execute_code", "write_workspace_file", hub_run.TOOL]
    said = lambda: {t.name: t.description for t in hub_files.tools(SESSION)}[hub_run.TOOL]  # noqa: E731
    assert pj.restrict(None, names) is None
    assert "For what execute_code's sandbox does not have: a network" in said()
    assert "Code that needs a network can run there too: hub_run_code" in pj.prompt_sections(None)[0]
    undo = chosen()
    try:
        assert pj.restrict(None, names) == ["execute_code"]
        assert "The user chose this for the conversation's code" in said() and "sandbox" not in said()
        assert "hub_run_code runs Python there" in pj.prompt_sections(None)[0]
        assert "Code that needs a network" not in pj.prompt_sections(None)[0]
    finally:
        undo()


def test_code_that_went_without_something_is_told_that_the_hub_has_it(monkeypatch):
    after = lambda **got: pj.result_note({}, {"content": json.dumps({"ok": False, **got})}, None)  # noqa: E731
    bound = {t.name for t in hub_files.tools(SESSION)}
    network, package = after(no_network=True), after(error="dependency install failed")
    assert "has a network: hub_run_code runs" in network and "the user approves each run" in network
    assert "hub_shell can install it with pip" in package and {"hub_run_code", "hub_shell"} <= bound
    assert after(error="ValueError: no") is None and after() is None
    undo = chosen()
    try:
        assert after(no_network=True) is None, "the conversation's code runs there already"
    finally:
        undo()
    monkeypatch.setattr(hub_kernel, "allowed", lambda: "the hub did not accept the platform sign-in")
    assert after(no_network=True) is None and after(error="dependency install failed") is None


def test_every_run_asks_and_shows_all_of_the_code():
    d = pj._before_tool({"name": hub_run.TOOL, "args": {"code": "import os\nprint(os.listdir('.'))"}}, None)
    assert d.verdict == "ask" and "print(os.listdir('.'))" in d.reason and "as you" in d.reason
    assert d.kind == "", "a run the agent proposes by itself is the user's alone to answer (stage 368)"
    # It showed the first twelve lines, so what the thirteenth does was approved unread (stage 363).
    long = "\n".join(f"x{i} = {i}" for i in range(400))
    assert f"```python\n{long}\n```" in pj._before_tool({"name": hub_run.TOOL, "args": {"code": long}}, None).reason
    assert "````python" in hub_run.question({"name": hub_run.TOOL, "args": {"code": 's = """```"""\nprint(s)'}}), \
        "backticks in the code do not close the card"
    # Where the user has all of the conversation's code there, their bypass may answer (stage 332).
    undo = hub_run.bind_request({"codeOnHub": True})
    assert pj._before_tool({"name": hub_run.TOOL, "args": {"code": long}}, None).kind == pj.RUN_KIND
    undo()


class FakeHub:
    """A hub folder as a dict; the run is a function of what is there."""

    url = "http://127.0.0.1:8010"

    def __init__(self, effect):
        self.files, self.stamp, self.effect, self.dirs = {}, 0, effect, set()

    def ensure_server(self, *a):
        return "/user/alice/"

    def stat(self, path):
        if path in self.dirs:
            return {"type": "directory"}
        if path in self.files:
            return {"type": "file", "size": len(self.files[path][0]), "last_modified": self.files[path][1]}
        raise HubError(f"there is no {path!r} on the hub")

    def make_dir(self, path):
        self.dirs.add(path)

    def put_file(self, path, data):
        parts = path.split("/")[:-1]
        self.dirs.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))
        self.stamp += 1
        self.files[path] = (data, f"t{self.stamp}")

    def read_file(self, path):
        return self.files[path][0]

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

    def list_dir(self, path):
        out = [{"name": d.rsplit("/", 1)[-1], "path": d, "type": "directory"} for d in self.dirs
               if d.rsplit("/", 1)[0] == path]
        out += [{"name": f.rsplit("/", 1)[-1], "path": f, "type": "file", "size": len(v[0]), "last_modified": v[1]}
                for f, v in self.files.items() if f.rsplit("/", 1)[0] == path]
        return out


def test_inputs_go_beside_the_code_and_what_it_writes_comes_back_with_a_file_id(monkeypatch):
    ws = session_workspace_dir(SESSION)
    (ws / "points.csv").write_text("x,y\n1,2\n")
    (ws / "unused.csv").write_text("a\n")

    def effect(hub, root):
        assert hub.files[f"{root}/points.csv"][0] == b"x,y\n1,2\n", "the named input is there before the run"
        hub.put_file(f"{root}/out/summary.csv", b"n\n1\n")
        return {"ok": True, "exit": 0, "stdout": "1 row\n", "stderr": ""}

    fake = FakeHub(effect)
    monkeypatch.setattr(hub_run, "shell", lambda hub, cmd, cwd, secs: (cmd == f"python {hub_run.SCRIPT}" or 1 / 0)
                        and fake.effect(hub, cwd))
    got = hub_run.run_code(fake, SESSION, "import pandas as pd\nd = pd.read_csv('points.csv')\nd.to_csv('out/summary.csv')")
    root = hub_run.folder_for(ws)
    assert got["ok"] and got["inputs_sent"] == ["points.csv"], "only what the code names is sent"
    assert fake.files[f"{root}/{hub_run.SCRIPT}"][0].startswith(b"import pandas")
    (out,) = got["outputs"]
    assert out["path"] == "out/summary.csv" and (ws / "out/summary.csv").read_bytes() == b"n\n1\n"
    assert out["filename"] == "summary.csv" and out["download_url"].endswith(f"/{out['file_id']}/download"), \
        "one object names the same file in all three keys (the Downloads panel)"
    assert got["stdout"] == "1 row\n" and got["where"].endswith(root)


@pytest.mark.parametrize("many", [False, True])
def test_what_could_not_be_looked_at_after_the_run_is_said(monkeypatch, many):
    # With a hub token that ended during a run of five minutes, its files were missing without a word (stage 362).
    def effect(hub, root):
        if many:
            monkeypatch.setattr(hub_run, "WALK_LIMIT", 1)
            hub.make_dir(f"{root}/deeper")
        else:
            monkeypatch.setattr(hub, "list_dir", refused)
        return {"ok": True, "exit": 0, "stdout": "", "stderr": ""}

    def refused(path):
        raise HubError("the hub answered 403")

    fake = FakeHub(effect)
    monkeypatch.setattr(hub_run, "shell", lambda hub, cmd, cwd, secs: fake.effect(hub, cwd))
    got = hub_run.run_code(fake, SESSION, "print(1)")
    assert got["ok"] and got["outputs"] == [] and len(got["not_copied"]) == 1
    assert ("deeper" if many else "403") in got["not_copied"][0]


REAL = {k: os.environ.get(f"AGENT_TEST_JUPYTERHUB_JWT_{k}", "") for k in ("URL", "SECRET")}


@pytest.mark.integration
@pytest.mark.skipif(not all(REAL.values()), reason="set AGENT_TEST_JUPYTERHUB_JWT_URL and _SECRET")
def test_a_conversations_code_on_a_real_hub(monkeypatch):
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
    undo = chosen()
    ws = session_workspace_dir(SESSION)
    (ws / "points.csv").write_text("x,y\n1,2\n3,4\n")
    try:
        t = {x.name: x for x in hub_files.tools(SESSION)}
        started = time.monotonic()
        got = json.loads(t[hub_run.TOOL].invoke({"code": (
            "import csv, os, sys\n"
            "rows = list(csv.DictReader(open('points.csv')))\n"
            "os.makedirs('out', exist_ok=True)\n"
            "open('out/sum.txt', 'w').write(str(sum(int(r['x']) for r in rows)))\n"
            "print(len(rows), 'rows on', sys.executable)\n")}))
        took = time.monotonic() - started
        assert got["ok"], got
        assert got["stdout"].startswith("2 rows on") and [o["path"] for o in got["outputs"]] == ["out/sum.txt"], got
        assert (ws / "out/sum.txt").read_text() == "4" and took < 30, took
        again = json.loads(t[hub_run.TOOL].invoke({"code": "import time; time.sleep(30)", "timeout_seconds": 5}))
        assert again.get("timed_out") and again["exit"] is None
    finally:
        undo()
        try:
            call = {x.name: x for x in hub_files.tools(SESSION)}
            call["hub_shell"].invoke({"command": f"rm -rf {hub_run.folder_for(ws)}"})
        finally:
            identity.reset_user(token)
            hub_auth.forget()
