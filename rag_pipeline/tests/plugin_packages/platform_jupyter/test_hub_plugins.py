"""A user's own tool plugin run on their JupyterHub server instead of the sandbox (stage 193.11).

Offline: who may choose it, that a call goes where it was chosen, and the hub runner against a
fake hub whose shell really runs the harness. Against a hub with ``jupyterhub-jwtauthenticator-v2``,
opt in with ``AGENT_TEST_JUPYTERHUB_JWT_URL`` and ``_SECRET``, as test_hub_auth does."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_runtime import identity, plugins, sandboxed_plugins as sp, user_skills
from agent_runtime.code_execution import session_workspace_dir
from agent_runtime.plugins.packages import platform_jupyter as pj
from agent_runtime.plugins.packages.platform_jupyter import hub_auth, hub_plugins
from agent_runtime.plugins.packages.platform_jupyter.hub import HubError
from rag_pipeline.tests.moderation import listed

ALICE = "http://cilogon.org/serverE/users/137206"
BOB = "http://cilogon.org/serverE/users/999999"
SESSION = "conv-hubplugins"

TOOL_PY = b'''
def run(args, files):
    text = open(files["doc"]).read() if files.get("doc") else args.get("text", "")
    words = text.split()
    with open("out/words.txt", "w") as f:
        f.write("\\n".join(words))
    return {"count": len(words)}
'''


def package(name="word-count", tool="count_words_tool"):
    manifest = {"name": name, "description": "Counts words.", "license": "MIT",
                "tool": {"name": tool, "description": "Count the words in a text or a file.",
                         "parameters": {"text": {"type": "string", "default": "", "description": "Text."},
                                        "doc": {"type": "file", "default": "", "description": "A text file."}}}}
    return {"plugin.json": json.dumps(manifest).encode(), "tool.py": TOOL_PY,
            "tests.json": json.dumps([{"name": "three", "args": {"text": "a b c"}, "expect": {"count": 3}}]).encode()}


def user(uid):
    return identity.User(id=uid, role=4)


class LocalExecutor:
    """The sandbox, as test_sandboxed_plugins has it: the harness with this Python in a temp dir."""

    def __init__(self, tmp):
        self.tmp, self.calls = tmp, []

    def execute(self, code, **kw):
        self.calls.append(kw)
        work = Path(self.tmp) / f"run{len(self.calls)}"
        work.mkdir()
        for spec in kw.get("input_files") or []:
            (work / spec["dest"]).write_bytes(Path(spec["source"]).read_bytes())
        p = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, timeout=60)
        return SimpleNamespace(stdout=p.stdout, stderr=p.stderr, error=None if p.returncode == 0 else "failed",
                               artifacts=[], exit_code=p.returncode)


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
    ex = LocalExecutor(tmp_path)
    monkeypatch.setattr(sp, "_executor", lambda: ex)
    return ex


def test_the_hub_is_a_registered_runner_offered_only_where_the_caller_reaches_a_hub(monkeypatch):
    assert "hub" in sp.RUNNERS
    assert sp.runners_available() == ["sandbox", "hub"], "configured, in local mode"
    monkeypatch.delenv("AGENT_PLATFORM_JUPYTER_URL")
    assert sp.runners_available() == ["sandbox"]


def test_someone_who_reaches_the_hub_as_themselves_is_offered_it_in_the_page(monkeypatch):
    """On a route no turn says who asks, so it was never offered where the hub is reached as each user (stage 368)."""
    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_AUTH", "jwt")
    mine = user_skills.create(user(ALICE), package())
    choices = lambda who: user_skills.view(mine, who)["runsOnChoices"]  # noqa: E731
    signed_in = identity.User(id=ALICE, role=4, credential="header.payload.sig")
    assert choices(signed_in) == ["sandbox", "hub"] and choices(user(ALICE)) == ["sandbox"]
    assert identity.current_user() is None, "and the request is nobody's again"
    monkeypatch.setattr(hub_auth, "refused", lambda url, sign_in, *a, **k: "the hub did not accept the platform sign-in")
    assert choices(signed_in) == ["sandbox"], "whom the hub turned away"


def test_only_the_owner_moves_a_plugin_and_only_once_installed():
    mine = user_skills.create(user(ALICE), package())
    assert user_skills.view(mine, user(ALICE))["runsOn"] == "sandbox"
    assert user_skills.view(mine, user(ALICE))["runsOnChoices"] == ["sandbox", "hub"]
    user_skills.set_runs_on(user(ALICE), mine["id"], "hub")
    assert user_skills.view(mine, user(ALICE))["runsOn"] == "hub"
    (record, _files), = user_skills.installed_plugins(user(ALICE))
    assert record["runs_on"] == "hub"
    user_skills.set_runs_on(user(ALICE), mine["id"], "sandbox")
    assert "runs_on" not in user_skills.installed_plugins(user(ALICE))[0][0]

    theirs = user_skills.create(user(BOB), package(name="bobs-count", tool="bobs_count_tool"))
    listed(user(BOB), theirs["id"])
    with pytest.raises(user_skills.Conflict, match="not installed"):
        user_skills.set_runs_on(user(ALICE), theirs["id"], "sandbox")
    user_skills.install(user(ALICE), theirs["id"])
    with pytest.raises(user_skills.Invalid, match="someone else's plugin"):
        user_skills.set_runs_on(user(ALICE), theirs["id"], "hub")
    assert user_skills.view(theirs, user(ALICE))["runsOnChoices"] == ["sandbox"]
    with pytest.raises(user_skills.Invalid, match="a plugin runs in"):
        user_skills.set_runs_on(user(ALICE), mine["id"], "the-moon")


def test_a_call_goes_where_its_user_chose_and_says_so(env, monkeypatch):
    seen = []
    elsewhere = LocalExecutor(Path(env.tmp) / "elsewhere")
    Path(elsewhere.tmp).mkdir()

    def fake_runner(code, staging, requirements, session, label, timeout):
        seen.append(label)
        return elsewhere.execute(code, input_files=staging)

    monkeypatch.setitem(sp.RUNNERS, "hub", (fake_runner, lambda: True))
    rec = user_skills.create(user(ALICE), package())
    reg = plugins.registry()
    ctx = lambda: plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True)  # noqa: E731
    token = identity.set_user(user(ALICE))
    try:
        before = len(env.calls)
        tool = {t.name: t for t in reg.resolve_tools(ctx())}["count_words_tool"]
        out = json.loads(tool.invoke({"text": "x y"}))
        assert out["ok"] and "ran_on" not in out and len(env.calls) == before + 1, "the sandbox by default"
        user_skills.set_runs_on(user(ALICE), rec["id"], "hub")
        tool = {t.name: t for t in reg.resolve_tools(ctx())}["count_words_tool"]
        out = json.loads(tool.invoke({"text": "x y z"}))
        assert out["ok"] and out["result"]["count"] == 3 and out["ran_on"] == "hub" and seen == ["count_words_tool"]
        assert len(env.calls) == before + 1, "nothing ran in the sandbox"
        assert out["untrusted"].startswith("Written by the user plugin"), "still marked as a plugin's words"
        monkeypatch.setitem(sp.RUNNERS, "hub", (fake_runner, lambda: False))
        out = json.loads(tool.invoke({"text": "x"}))
        assert not out["ok"] and "not available" in out["error"] and seen == ["count_words_tool"]
    finally:
        identity.reset_user(token)


def test_the_requirements_are_installed_once_quoted_and_a_failed_install_is_named():
    cmd = hub_plugins.command(["shapely>=2", "pyproj"])
    assert "'shapely>=2'" in cmd and "--target \"$D\"" in cmd and ".complete" in cmd and "exit 97" in cmd
    assert hub_plugins.deps_dir(["a", "b"]) == hub_plugins.deps_dir(["b", "a"]), "a set, in any order"
    assert hub_plugins.command([]) == "python plugin_run.py"


class ShellHub:
    """A hub folder as a dict, whose shell really runs ``python plugin_run.py`` in a copy of it."""

    url = "http://127.0.0.1:8010"

    def __init__(self, tmp):
        self.files, self.dirs, self.stamp, self.tmp, self.commands = {}, set(), 0, Path(tmp), []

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
               if d.rsplit("/", 1)[0] == path and d != path]
        out += [{"name": f.rsplit("/", 1)[-1], "path": f, "type": "file", "size": len(v[0]), "last_modified": v[1]}
                for f, v in self.files.items() if f.rsplit("/", 1)[0] == path]
        return out

    def shell(self, cmd, cwd, secs):
        self.commands.append(cmd)
        if cmd.startswith("rm -rf"):
            root = cmd.split("'")[1] if "'" in cmd else cmd.split()[2].rstrip(";")
            self.files = {k: v for k, v in self.files.items() if not k.startswith(root + "/")}
            self.dirs = {d for d in self.dirs if not (d == root or d.startswith(root + "/"))}
            return {"ok": True, "exit": 0, "stdout": "", "stderr": ""}
        work = self.tmp / "hubrun"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        for k, (data, _s) in self.files.items():
            if k.startswith(cwd + "/"):
                (work / k[len(cwd) + 1:]).parent.mkdir(parents=True, exist_ok=True)
                (work / k[len(cwd) + 1:]).write_bytes(data)
        p = subprocess.run([sys.executable, "plugin_run.py"], cwd=work, capture_output=True, text=True, timeout=60)
        for f in work.rglob("*"):
            if f.is_file():
                rel = f.relative_to(work).as_posix()
                if self.files.get(f"{cwd}/{rel}", (None,))[0] != f.read_bytes():
                    self.put_file(f"{cwd}/{rel}", f.read_bytes())
        return {"ok": p.returncode == 0, "exit": p.returncode, "stdout": p.stdout, "stderr": p.stderr}


def test_the_hub_runner_puts_the_inputs_beside_the_harness_brings_outputs_back_and_cleans_up(env, monkeypatch):
    from agent_runtime import file_store

    hub = ShellHub(env.tmp)
    how = []
    monkeypatch.setattr(hub_plugins, "shell",
                        lambda h, cmd, cwd, secs, **kw: how.append(kw) or hub.shell(cmd, cwd, secs))
    session = file_store.set_session(SESSION)
    try:
        ws = session_workspace_dir(SESSION)
        doc = ws / "doc.txt"
        doc.write_text("one two three four")
        code = sp._harness(package(), "tool.py", [{"name": "count_words_tool", "args": {}, "files": {"doc": "doc.txt"}}])
        got = hub_plugins.run(code, [{"source": str(doc), "dest": "doc.txt"}], [], SESSION, "count_words_tool", 60,
                              hub=hub)
    finally:
        file_store.reset_session(session)
    rows = sp._parse(got.stdout)
    assert rows and rows[0]["result"] == {"count": 4}, got
    (art,) = got.artifacts
    assert art["filename"] == "words.txt" and art["download_url"].endswith(f"/{art['file_id']}/download")
    assert (ws / "plugin_out/count_words_tool/out/words.txt").read_text() == "one\ntwo\nthree\nfour"
    assert not any("plugin-runs/" in k for k in hub.files), "the call's folder is removed"
    assert how == [{}, {"stop": None}], "after Stop too"
    assert got.backend == "hub" and got.error is None


def test_what_it_wrote_and_could_not_be_copied_back_is_an_error(env, monkeypatch):
    # The call's folder is removed at its end, so nobody would find it later (stage 362).
    hub = ShellHub(env.tmp)

    def shell(h, cmd, cwd, secs):
        if not cmd.startswith("rm -rf"):
            monkeypatch.setattr(hub, "list_dir", refused)
            return {"ok": True, "exit": 0, "stdout": "", "stderr": ""}
        return hub.shell(cmd, cwd, secs)

    def refused(path):
        raise HubError("the hub answered 403")

    monkeypatch.setattr(hub_plugins, "shell", shell)
    got = hub_plugins.run("print(1)", [], [], SESSION, "t", 10, hub=hub)
    assert "could not be copied back" in got.error and "403" in got.error

    hub = ShellHub(env.tmp)                       # nor one file whose copy fails (stage 406)
    monkeypatch.setattr(hub_plugins, "shell", lambda h, cmd, cwd, secs, **kw: hub.shell(cmd, cwd, secs))

    def full(path, dest):
        raise HubError("the agent's disk is full")

    hub.download = full
    got = hub_plugins.run("open('made.csv', 'w').write('a')", [], [], SESSION, "t", 10, hub=hub)
    assert "made.csv: the agent's disk is full" in got.error


def test_a_hub_that_cannot_be_reached_is_an_error_result_not_a_crash(monkeypatch):
    def refuse():
        raise HubError("signed out")

    monkeypatch.setattr(hub_plugins, "_hub", refuse)
    got = hub_plugins.run("print(1)", [], [], None, "t", 10)
    assert got.exit_code is None and "could not be reached" in got.error


REAL = {k: os.environ.get(f"AGENT_TEST_JUPYTERHUB_JWT_{k}", "") for k in ("URL", "SECRET")}


@pytest.mark.integration
@pytest.mark.skipif(not all(REAL.values()), reason="set AGENT_TEST_JUPYTERHUB_JWT_URL and _SECRET")
def test_a_users_own_plugin_on_a_real_hub(monkeypatch):
    import jwt

    from agent_runtime import file_store

    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", REAL["URL"])
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_AUTH", "jwt")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_JWT_COOKIE", "jwt-access-token")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    hub_auth.forget()
    platform_jwt = jwt.encode({"id": ALICE, "role": 4, "username": "dora", "exp": int(time.time()) + 3600},
                              REAL["SECRET"], algorithm="HS256")
    token = identity.set_user(identity.User(id=ALICE, role=4, credential=platform_jwt))
    session = file_store.set_session(SESSION)
    try:
        assert "hub" in sp.runners_available()
        ws = session_workspace_dir(SESSION)
        (ws / "doc.txt").write_text("alpha beta gamma")
        code = sp._harness(package(), "tool.py", [{"name": "count_words_tool", "args": {}, "files": {"doc": "doc.txt"}}])
        got = hub_plugins.run(code, [{"source": str(ws / "doc.txt"), "dest": "doc.txt"}], [], SESSION,
                              "count_words_tool", 120)
        rows = sp._parse(got.stdout)
        assert got.error is None and rows and rows[0]["result"] == {"count": 3}, (got.error, got.stderr)
        assert [a["filename"] for a in got.artifacts] == ["words.txt"]
        hub = hub_plugins._hub()
        hub.ensure_server()             # exists() counts a server it cannot reach as a yes
        assert not hub.exists(f"iguide-agent/{ws.name}/plugin-runs"), "nothing left on the hub"
    finally:
        file_store.reset_session(session)
        identity.reset_user(token)
        hub_auth.forget()
