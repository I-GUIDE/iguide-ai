"""The hub account's files from the conversation: list a folder, copy a file in (stage 193.4).

Offline against a fake contents API (``Hub``'s injectable ``http``). Against a real hub, opt in
with ``AGENT_TEST_JUPYTERHUB_URL``, ``_USER`` and ``_TOKEN`` (``scripts/local_jupyterhub/``)."""
from __future__ import annotations

import base64
import json
import os
from urllib.parse import unquote, urlsplit

import pytest

from agent_runtime import file_store, identity
from agent_runtime.code_execution import session_workspace_dir
from agent_runtime.plugins.packages import notebook as nbp
from agent_runtime.plugins.packages import platform_jupyter as pj
from agent_runtime.plugins.packages.platform_jupyter import hub_files
from agent_runtime.plugins.packages.platform_jupyter.hub import Hub

SESSION = "conv-hubfiles"
NB = dict(nbp.EMPTY, cells=[{"cell_type": "code", "id": "a", "metadata": {}, "execution_count": None,
                             "outputs": [], "source": ["x = 1\n"]}])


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


class Contents:
    """A hub's user API (one ready server) and its server's contents API over a dict of paths."""

    def __init__(self, files):
        self.files, self.calls = files, []

    def __call__(self, method, url, body):
        parts = urlsplit(url)
        self.calls.append((method, parts.path, parts.query))
        if parts.path == "/hub/api/users/alice":
            return 200, {"servers": {"": {"ready": True, "url": "/user/alice/"}}}
        assert method == "GET" and parts.path.startswith("/user/alice/api/contents"), (method, url)
        path = unquote(parts.path[len("/user/alice/api/contents"):]).strip("/")
        if path and path not in self.files:
            return 404, {"message": f"No such file or directory: {path}"}
        item = self.files.get(path, "dir")
        kind = "directory" if item == "dir" else "notebook" if isinstance(item, dict) else "file"
        model = {"name": path.rsplit("/", 1)[-1], "path": path, "type": kind, "last_modified": "2026-12-05T01:00:00Z",
                 "size": None if kind == "directory" else len(json.dumps(item) if kind == "notebook" else item)}
        if "content=1" not in parts.query:
            return 200, model
        if kind == "directory":
            prefix = f"{path}/" if path else ""
            names = {p[len(prefix):].split("/")[0] for p in self.files if p.startswith(prefix) and p != path}
            model["content"] = [self(method, f"http://h/user/alice/api/contents/{prefix}{n}?content=0", None)[1]
                                for n in sorted(names)]
        elif kind == "notebook":
            model["content"] = item
        else:
            model.update(format="base64", content=base64.b64encode(item).decode())
        return 200, model


def tools(files):
    fake = Contents(files)
    made = hub_files.tools(SESSION, hub_factory=lambda url, user, token: Hub(url, user, token, http=fake))
    return {t.name: t for t in made}, fake


def call(t, name, **args):
    return json.loads(t[name].invoke(args))


FILES = {"work": "dir", "work/demo.ipynb": NB, "work/data.csv": b"a,b\n1,2\n", "notes.txt": b"hi", "zeta": "dir"}


def test_a_folder_lists_folders_first_with_types_and_sizes():
    t, _ = tools(FILES)
    home = call(t, "hub_files")
    assert [(e["name"], e["type"]) for e in home["entries"]] == [("work", "directory"), ("zeta", "directory"),
                                                                ("notes.txt", "file")]
    work = call(t, "hub_files", path="/work/")
    assert work["path"] == "work" and work["parent"] == ""
    assert work["lab"] == "http://127.0.0.1:8010/hub/user-redirect/lab/tree/work", \
        "JupyterLab opens in the user's own tab and hub sign-in, never with the token"
    assert "tok" not in json.dumps(work)
    assert {e["name"]: e["type"] for e in work["entries"]} == {"data.csv": "file", "demo.ipynb": "notebook"}
    assert all("size" in e for e in work["entries"])


def test_a_path_out_of_the_home_or_missing_is_refused_and_says_so():
    t, fake = tools(FILES)
    got = call(t, "hub_files", path="work/../../etc")
    assert not got["ok"] and "leaves the home folder" in got["error"]
    assert not [c for c in fake.calls if "etc" in c[1]], "nothing was asked of the hub"
    assert "is a notebook, not a folder" in call(t, "hub_files", path="work/demo.ipynb")["error"]
    assert "HTTP 404" in call(t, "hub_files", path="gone")["error"]
    assert "there is no 'gone' on the hub" in call(t, "hub_fetch", path="gone")["error"]
    assert "is a folder" in call(t, "hub_fetch", path="work")["error"]


def test_a_notebook_comes_into_the_working_directory_and_the_downloads():
    t, _ = tools(FILES)
    got = call(t, "hub_fetch", path="work/demo.ipynb")
    assert got["ok"] and got["path"] == "hub/work/demo.ipynb" and got["type"] == "notebook", got
    saved = nbp.load(session_workspace_dir(SESSION) / "hub/work/demo.ipynb")
    assert saved["cells"][0]["source"] == ["x = 1\n"]
    assert got["filename"] == "demo.ipynb" and got["download_url"].endswith(f"/{got['file_id']}/download"), \
        "one object names the same file in all three keys (the Downloads panel)"
    assert "notebook_read(path='hub/work/demo.ipynb')" in got["note"]


def test_a_file_comes_in_as_bytes_and_an_earlier_copy_is_kept_unless_replaced():
    files = dict(FILES)
    t, _ = tools(files)
    assert call(t, "hub_fetch", path="work/data.csv")["size"] == 8
    local = session_workspace_dir(SESSION) / "hub/work/data.csv"
    assert local.read_bytes() == b"a,b\n1,2\n"
    local.write_bytes(b"changed here")
    files["work/data.csv"] = b"a,b\n3,4\n"
    again = call(t, "hub_fetch", path="work/data.csv")
    assert again["already_here"] and "replace=true" in again["note"] and local.read_bytes() == b"changed here"
    assert call(t, "hub_fetch", path="work/data.csv", replace=True)["ok"]
    assert local.read_bytes() == b"a,b\n3,4\n"


def test_a_file_over_the_limit_is_left_on_the_hub(monkeypatch):
    monkeypatch.setattr(hub_files, "FETCH_MB", 0)
    t, fake = tools(FILES)
    got = call(t, "hub_fetch", path="work/data.csv")
    assert not got["ok"] and "read it in a cell on the hub kernel" in got["error"]
    assert not [c for c in fake.calls if "content=1" in c[2]], "the content was never asked for"


def test_the_tools_are_local_and_dev_only_and_the_panel_declares_only_them(monkeypatch):
    from agent_runtime.plugins.manifest import validate_panel

    names = {t.name for t in pj.make_platform_jupyter_tools(SESSION)}
    assert {"hub_files", "hub_fetch", pj.TOOL} <= names
    monkeypatch.setenv("AGENT_MODE", "token")
    assert {t.name for t in pj.make_platform_jupyter_tools(SESSION)} == {pj.TOOL}
    validate_panel("platform_jupyter", pj.PLUGIN.panel)
    tools_used = {c["tool"] for c in pj.PLUGIN.panel["controls"] if c.get("action") == "tool"}
    assert tools_used == {"hub_files", "hub_fetch", "hub_save", "hub_manage", "hub_sendable", "hub_kernels"}, \
        "the browser's buttons are the plugin's own hub tools (writes since 193.6, the kernel selector 193.8)"
    replace = [c for c in pj.PLUGIN.panel["controls"] if c.get("label") == "Copy again"][0]
    assert replace["args"]["replace"] is True


REAL = {k: os.environ.get(f"AGENT_TEST_JUPYTERHUB_{k}", "") for k in ("URL", "USER", "TOKEN")}


@pytest.mark.integration
@pytest.mark.skipif(not all(REAL.values()), reason="set AGENT_TEST_JUPYTERHUB_URL, _USER and _TOKEN")
def test_the_files_of_a_real_hub(monkeypatch):
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", REAL["URL"])
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_USER", REAL["USER"])
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_TOKEN", REAL["TOKEN"])
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    hub = Hub(REAL["URL"], REAL["USER"], REAL["TOKEN"])
    hub.ensure_server()
    hub.make_dir("hubfiles-test")
    hub.put_notebook("hubfiles-test/real.ipynb", NB)
    hub.put_file("hubfiles-test/data.csv", b"a,b\n1,2\n")
    try:
        t = {x.name: x for x in hub_files.tools(SESSION)}
        listed = call(t, "hub_files", path="hubfiles-test")
        assert {e["name"]: e["type"] for e in listed["entries"]} == {"data.csv": "file", "real.ipynb": "notebook"}
        assert call(t, "hub_fetch", path="hubfiles-test/real.ipynb")["path"] == "hub/hubfiles-test/real.ipynb"
        assert call(t, "hub_fetch", path="hubfiles-test/data.csv")["size"] == 8
        assert nbp.load(session_workspace_dir(SESSION) / "hub/hubfiles-test/real.ipynb")["cells"][0]["source"]
    finally:
        hub.delete("hubfiles-test/real.ipynb")
        hub.delete("hubfiles-test/data.csv")
        hub.delete("hubfiles-test")
