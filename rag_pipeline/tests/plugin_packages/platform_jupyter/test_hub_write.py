"""Writing to the hub account's home (stage 193.6): send a file or a notebook back, make a folder or
a notebook, rename or move, duplicate, delete, and restore points; and the questions asked first.

Offline against a fake contents API that keeps its files in a dict. Against a real hub, opt in with
``AGENT_TEST_JUPYTERHUB_URL``, ``_USER`` and ``_TOKEN`` (``scripts/local_jupyterhub/``)."""
from __future__ import annotations

import base64
import json
import os
import uuid
from urllib.parse import unquote, urlsplit

import pytest

from agent_runtime import file_store, identity
from agent_runtime.code_execution import session_workspace_dir
from agent_runtime.plugins.packages import notebook as nbp
from agent_runtime.plugins.packages import platform_jupyter as pj
from agent_runtime.plugins.packages.platform_jupyter import hub_files
from agent_runtime.plugins.packages.platform_jupyter.hub import Hub

SESSION = "conv-hubwrite"
NB = dict(nbp.EMPTY, cells=[nbp.new_cell("code", "x = 1")])


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_PUBLIC_BASE_URL", "")
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", "http://127.0.0.1:8010")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_USER", "alice")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_TOKEN", "tok")
    monkeypatch.delenv("UPLOAD_FOLDER", raising=False)
    user = identity.set_user(identity.User(id="alice", role=4))
    session = file_store.set_session(SESSION)
    yield tmp_path
    file_store.reset_session(session)
    identity.reset_user(user)


class Home:
    """A user server's contents API over a dict: path -> "dir", bytes, or a notebook dict."""

    def __init__(self, files=None):
        self.files = {"": "dir", **(files or {})}
        self.checkpoints, self.calls = {}, []

    def _model(self, path):
        item = self.files[path]
        kind = "directory" if item == "dir" else "notebook" if isinstance(item, dict) else "file"
        return {"name": path.rsplit("/", 1)[-1], "path": path, "type": kind, "size": None if kind == "directory" else 1,
                "last_modified": "2026-12-05T02:00:00Z"}

    def __call__(self, method, url, body):
        parts = urlsplit(url)
        self.calls.append((method, unquote(parts.path), body))
        if parts.path == "/hub/api/users/alice":
            return 200, {"servers": {"": {"ready": True, "url": "/user/alice/"}}}
        rest = unquote(parts.path[len("/user/alice/api/contents"):]).strip("/")
        cp = None
        if "/checkpoints" in rest or rest.endswith("checkpoints"):
            rest, _, cp = rest.partition("/checkpoints")
            cp = cp.strip("/")
        path = rest
        parent = path.rsplit("/", 1)[0] if "/" in path else ""
        if cp is not None:
            if method == "GET":
                return 200, self.checkpoints.get(path, [])
            if method == "POST" and not cp:
                c = {"id": "checkpoint", "last_modified": "2026-12-05T02:01:00Z"}
                self.checkpoints[path] = [c]
                self._saved = {path: self.files[path]}
                return 201, c
            self.files[path] = self._saved[path]
            return 204, None
        if method == "GET":
            return (200, self._model(path)) if path in self.files else (404, {"message": "No such file"})
        if method == "PUT":
            if parent not in self.files:
                return 404, {"message": "No such directory"}
            self.files[path] = "dir" if body["type"] == "directory" else body["content"] if body["type"] == "notebook" \
                else base64.b64decode(body["content"])
            return 201, self._model(path)
        if method == "PATCH":
            new = body["path"]
            if new in self.files:
                return 409, {"message": "File already exists"}
            self.files[new] = self.files.pop(path)
            return 200, self._model(new)
        if method == "DELETE":
            if path not in self.files:
                return 404, {"message": "No such file"}
            del self.files[path]
            return 204, None
        if method == "POST" and body.get("copy_from"):
            src = body["copy_from"]
            stem, dot, ext = src.rsplit("/", 1)[-1].partition(".")
            new = f"{path + '/' if path else ''}{stem}-Copy1{dot}{ext}"
            self.files[new] = self.files[src]
            return 201, self._model(new)
        if method == "POST":
            new = f"{path + '/' if path else ''}Untitled.ipynb"
            self.files[new] = dict(nbp.EMPTY)
            return 201, self._model(new)
        raise AssertionError((method, url))


def tools(home):
    made = hub_files.tools(SESSION, hub_factory=lambda url, user, token: Hub(url, user, token, http=home))
    return {t.name: t for t in made}


def call(t, name, **args):
    return json.loads(t[name].invoke(args))


def working(rel, data):
    path = session_workspace_dir(SESSION) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data) if isinstance(data, bytes) else nbp.save(path, data)
    return path


def test_a_copy_goes_back_where_it_came_from_and_an_existing_file_is_not_overwritten_unasked():
    home = Home({"work": "dir", "work/a.ipynb": NB})
    t = tools(home)
    working("hub/work/a.ipynb", dict(NB, cells=[nbp.new_cell("code", "x = 2")]))
    refused = call(t, "hub_save", source="hub/work/a.ipynb")
    assert not refused["ok"] and "replace=true" in refused["error"]
    assert home.files["work/a.ipynb"]["cells"][0]["source"] == ["x = 1"], "nothing was written"
    got = call(t, "hub_save", source="hub/work/a.ipynb", replace=True)
    assert got["ok"] and got["hub_path"] == "work/a.ipynb" and got["replaced"]
    assert home.files["work/a.ipynb"]["cells"][0]["source"] == ["x = 2"]
    assert got["lab"].endswith("/hub/user-redirect/lab/tree/work/a.ipynb")


def test_a_conversation_file_goes_to_the_home_or_where_to_says_making_folders():
    home = Home()
    t = tools(home)
    working("results/out.csv", b"a,b\n1,2\n")
    assert call(t, "hub_save", source="results/out.csv")["hub_path"] == "out.csv"
    got = call(t, "hub_save", source="results/out.csv", to="exports/2026/out.csv")
    assert got["ok"] and home.files["exports"] == "dir" and home.files["exports/2026"] == "dir"
    assert home.files["exports/2026/out.csv"] == b"a,b\n1,2\n"
    rec = file_store.create_output_file("made.txt", "from a run")
    assert call(t, "hub_save", source=rec["file_id"])["hub_path"] == "made.txt"
    assert home.files["made.txt"] == b"from a run"
    assert "no file" in call(t, "hub_save", source="file_000000000000")["error"]
    assert "leaves the home folder" in call(t, "hub_save", source="results/out.csv", to="../x.csv")["error"]


def test_the_files_that_can_be_sent_are_the_working_directorys_newest_first():
    t = tools(Home())
    working("summary.csv", b"a\n")
    working("hub/work/a.ipynb", NB)
    working(".notebook/run.py", b"hidden")
    got = call(t, "hub_sendable")
    assert {f["path"] for f in got["files"]} == {"summary.csv", "hub/work/a.ipynb"}, "hidden files are not offered"
    assert got["files"][0]["path"] == "hub/work/a.ipynb", "newest first"


def test_folders_notebooks_renames_copies_and_deletes():
    home = Home({"work": "dir", "work/a.ipynb": NB, "old": "dir"})
    t = tools(home)
    assert call(t, "hub_manage", action="mkdir", path="work/sub")["ok"] and home.files["work/sub"] == "dir"
    assert "already on the hub" in call(t, "hub_manage", action="mkdir", path="work/sub")["error"]
    assert call(t, "hub_manage", action="new_notebook", path="work")["to"] == "work/Untitled.ipynb"
    moved = call(t, "hub_manage", action="rename", path="work/a.ipynb", to="old/a.ipynb")
    assert moved["to"] == "old/a.ipynb" and "work/a.ipynb" not in home.files
    home.files["work/b.ipynb"] = NB
    assert "nothing is overwritten" in call(t, "hub_manage", action="rename", path="work/b.ipynb", to="old/a.ipynb")["error"]
    assert call(t, "hub_manage", action="duplicate", path="old/a.ipynb")["to"] == "old/a-Copy1.ipynb"
    assert call(t, "hub_manage", action="delete", path="old/a-Copy1.ipynb")["ok"] and "old/a-Copy1.ipynb" not in home.files
    assert "cannot be deleted" in call(t, "hub_manage", action="delete", path="")["error"]
    assert "action is one of" in call(t, "hub_manage", action="chmod", path="x")["error"]


def test_a_restore_point_and_a_revert():
    home = Home({"a.ipynb": NB})
    t = tools(home)
    assert "no restore point" in call(t, "hub_manage", action="restore", path="a.ipynb")["error"]
    assert call(t, "hub_manage", action="checkpoint", path="a.ipynb")["checkpoint"]["id"] == "checkpoint"
    assert len(call(t, "hub_manage", action="checkpoints", path="a.ipynb")["checkpoints"]) == 1
    home.files["a.ipynb"] = dict(NB, cells=[])
    assert call(t, "hub_manage", action="restore", path="a.ipynb")["ok"]
    assert home.files["a.ipynb"]["cells"], "reverted"


def test_the_user_is_asked_before_an_overwrite_a_delete_or_a_revert_and_not_otherwise():
    q = pj.hub_write_question
    assert "Overwrite `work/a.ipynb`" in q({"name": "hub_save", "args": {"source": "hub/work/a.ipynb", "to": "work/a.ipynb", "replace": True}})
    assert "Delete `old/a.ipynb`" in q({"name": "hub_manage", "args": {"action": "delete", "path": "old/a.ipynb"}})
    assert "Revert `a.ipynb`" in q({"name": "hub_manage", "args": {"action": "restore", "path": "a.ipynb"}})
    for args in ({"action": "mkdir", "path": "x"}, {"action": "rename", "path": "a", "to": "b"},
                 {"action": "duplicate", "path": "a"}, {"action": "checkpoint", "path": "a"}):
        assert q({"name": "hub_manage", "args": args}) is None
    assert q({"name": "hub_save", "args": {"source": "a.csv"}}) is None
    assert pj._before_tool({"name": "hub_manage", "args": {"action": "delete", "path": "x"}}, None).verdict == "ask"


def test_the_panel_pins_each_action():
    by = {c["label"]: c for c in pj.PLUGIN.panel["controls"] if c.get("type") == "button"}
    assert by["Delete"]["args"] == {"action": "delete", "path": "{path}"}
    assert by["Revert"]["args"]["action"] == "restore" and by["Replace on hub"]["args"]["replace"] is True
    assert {c["tool"] for c in by.values()} == {"hub_files", "hub_fetch", "hub_save", "hub_manage", "hub_sendable",
                                                 "hub_kernels"}
    # A command or an in-place write is the agent's, asked or restore-pointed: no page button runs one.
    assert not {"hub_shell", "hub_write", "hub_edit"} & {c["tool"] for c in by.values()}


REAL = {k: os.environ.get(f"AGENT_TEST_JUPYTERHUB_{k}", "") for k in ("URL", "USER", "TOKEN")}


@pytest.mark.integration
@pytest.mark.skipif(not all(REAL.values()), reason="set AGENT_TEST_JUPYTERHUB_URL, _USER and _TOKEN")
def test_every_write_on_a_real_hub(monkeypatch):
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", REAL["URL"])
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_USER", REAL["USER"])
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_TOKEN", REAL["TOKEN"])
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    t = {x.name: x for x in hub_files.tools(SESSION)}
    root = f"hubwrite-{uuid.uuid4().hex[:6]}"
    hub = Hub(REAL["URL"], REAL["USER"], REAL["TOKEN"])
    try:
        working("results/out.csv", b"a,b\n1,2\n")
        working("demo.ipynb", NB)
        assert call(t, "hub_save", source="demo.ipynb", to=f"{root}/demo.ipynb")["ok"]
        assert call(t, "hub_save", source="results/out.csv", to=f"{root}/data/out.csv")["ok"]
        listed = {e["name"]: e["type"] for e in call(t, "hub_files", path=root)["entries"]}
        assert listed == {"data": "directory", "demo.ipynb": "notebook"}, listed
        assert "replace=true" in call(t, "hub_save", source="demo.ipynb", to=f"{root}/demo.ipynb")["error"]
        assert call(t, "hub_manage", action="mkdir", path=f"{root}/sub")["ok"]
        new = call(t, "hub_manage", action="new_notebook", path=f"{root}/sub")
        assert new["to"].startswith(f"{root}/sub/Untitled") and new["to"].endswith(".ipynb"), new
        dup = call(t, "hub_manage", action="duplicate", path=f"{root}/demo.ipynb")
        assert dup["to"].startswith(f"{root}/demo-Copy") and dup["to"].endswith(".ipynb"), dup
        moved = call(t, "hub_manage", action="rename", path=dup["to"], to=f"{root}/sub/moved.ipynb")
        assert moved["to"] == f"{root}/sub/moved.ipynb", moved
        assert "nothing is overwritten" in call(t, "hub_manage", action="rename", path=f"{root}/demo.ipynb",
                                                to=f"{root}/sub/moved.ipynb")["error"]
        assert call(t, "hub_manage", action="checkpoint", path=f"{root}/demo.ipynb")["checkpoint"]["id"]
        working("demo.ipynb", dict(NB, cells=[]))
        assert call(t, "hub_save", source="demo.ipynb", to=f"{root}/demo.ipynb", replace=True)["replaced"]
        assert call(t, "hub_manage", action="restore", path=f"{root}/demo.ipynb")["ok"]
        back = call(t, "hub_fetch", path=f"{root}/demo.ipynb", replace=True)
        assert nbp.load(session_workspace_dir(SESSION) / back["path"])["cells"], "the revert brought the cell back"
        deleted = call(t, "hub_manage", action="delete", path=f"{root}/sub/moved.ipynb")
        assert deleted["ok"], deleted
        assert "moved.ipynb" not in {e["name"] for e in call(t, "hub_files", path=f"{root}/sub")["entries"]}
        # A folder with files in it: this hub runs with its trash off, and then refuses it.
        refused = call(t, "hub_manage", action="delete", path=root)
        assert "delete what is inside first" in refused["error"] or refused["ok"], refused
    finally:
        hub.ensure_server()
        _empty(hub, root)


def _empty(hub, path):
    """Delete ``path`` deepest first: a hub without a trash refuses a folder with files in it."""
    try:
        for e in hub.list_dir(path):
            _empty(hub, e["path"]) if e["type"] == "directory" else hub.delete(e["path"])
    except Exception:  # noqa: BLE001 - already gone
        pass
    hub.delete(path)
