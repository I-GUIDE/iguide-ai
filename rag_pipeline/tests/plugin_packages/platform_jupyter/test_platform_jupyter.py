"""The platform_jupyter plugin (stage 193): a notebook in the working directory is uploaded to the
platform's JupyterHub as a dedicated test account, its code cells run in a fresh kernel there, the
outputs come back into the notebook, and the run's directory is removed.

The hub is a fake here, stubbed where the plugin uses it (``Hub``'s ``http`` and ``ws_connect``):
the REST calls land in a dict of files and sessions, and the kernel channel runs each cell's code
in one namespace of the test's own, answering with the kernel protocol's messages."""
from __future__ import annotations

import base64
import contextlib
import io
import json
import traceback

import pytest

from agent_runtime import file_store, identity, plugins
from agent_runtime.code_execution import session_workspace_dir
from agent_runtime.plugins.packages import notebook as nbp
from agent_runtime.plugins.packages import platform_jupyter as pj
from agent_runtime.plugins.packages.platform_jupyter import hub as hubmod

SESSION = "conv-pj"
URL = "https://jupyter.example.org"
TOKEN = "secret-hub-token-123"


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_PUBLIC_BASE_URL", "")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", URL)
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_USER", "iguide-agent-test")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_TOKEN", TOKEN)
    monkeypatch.delenv("UPLOAD_FOLDER", raising=False)
    user = identity.set_user(identity.User(id="alice", role=4))
    session = file_store.set_session(SESSION)
    yield tmp_path
    file_store.reset_session(session)
    identity.reset_user(user)


class FakeKernel:
    """The kernel channel: each execute_request runs in one namespace, answered with stream,
    execute_result or error, execute_reply and idle, plus one message for another client."""

    def __init__(self, hub):
        self.hub = hub
        # The kernel's working directory is the notebook's: open() reads the uploaded files.
        folder = hub.sessions["s1"]["path"].rsplit("/", 1)[0]

        def _open(name, *a, **kw):
            body = hub.files[f"{folder}/{name}"]
            return io.StringIO(base64.b64decode(body["content"]).decode())

        self.ns: dict = {"open": _open}
        self.queue: list = []
        self.count = 0
        self.closed = False

    def _msg(self, parent, kind, content):
        return json.dumps({"header": {"msg_type": kind}, "parent_header": {"msg_id": parent},
                           "content": content})

    def send(self, raw):
        req = json.loads(raw)
        assert req["header"]["msg_type"] == "execute_request"
        mid, code = req["header"]["msg_id"], req["content"]["code"]
        if "HANG" in code:
            return                                  # nothing ever comes back
        self.count += 1
        q = self.queue
        q.append(self._msg("someone-else", "stream", {"name": "stdout", "text": "not ours\n"}))
        q.append(self._msg(mid, "status", {"execution_state": "busy"}))
        q.append(self._msg(mid, "execute_input", {"execution_count": self.count, "code": code}))
        buf = io.StringIO()
        lines = code.rstrip().split("\n")
        try:
            with contextlib.redirect_stdout(buf):
                exec("\n".join(lines[:-1]), self.ns)
                try:
                    value = eval(lines[-1], self.ns)
                except SyntaxError:
                    exec(lines[-1], self.ns)
                    value = None
            if buf.getvalue():
                q.append(self._msg(mid, "stream", {"name": "stdout", "text": buf.getvalue()}))
            if value is not None:
                q.append(self._msg(mid, "execute_result", {"execution_count": self.count,
                                                           "data": {"text/plain": repr(value)},
                                                           "metadata": {}}))
            status = "ok"
        except Exception as exc:  # noqa: BLE001
            q.append(self._msg(mid, "error", {"ename": type(exc).__name__, "evalue": str(exc),
                                              "traceback": traceback.format_exc().splitlines()}))
            status = "error"
        q.append(self._msg(mid, "execute_reply", {"status": status, "execution_count": self.count}))
        q.append(self._msg(mid, "status", {"execution_state": "idle"}))

    def recv(self, timeout=None):
        if not self.queue:
            raise TimeoutError
        return self.queue.pop(0)

    def close(self):
        self.closed = True


class FakeHub:
    def __init__(self, *, running=True, echo_token_on=None):
        self.running = running
        self.files: dict = {}
        self.dirs: set = set()
        self.sessions: dict = {}
        self.calls: list = []
        self.kernel = None
        self.interrupted = 0
        self.echo_token_on = echo_token_on

    def http(self, method, url, body):
        self.calls.append((method, url))
        path = url.split("?")[0]
        if self.echo_token_on and self.echo_token_on in path:
            return 500, {"message": f"bad token {TOKEN}"}
        if path.endswith("/hub/api/users/iguide-agent-test"):
            server = {"ready": True, "url": "/user/iguide-agent-test/"} if self.running else {}
            return 200, {"name": "iguide-agent-test", "servers": {"": server} if server else {}}
        if path.endswith("/hub/api/users/iguide-agent-test/server"):
            self.running = True
            return 202, None
        prefix = f"{URL}/user/iguide-agent-test/api/"
        assert path.startswith(prefix), path
        rest = path[len(prefix):]
        if rest.startswith("contents/"):
            rel = rest[len("contents/"):]
            if method == "PUT":
                if body["type"] == "directory":
                    self.dirs.add(rel)
                else:
                    self.files[rel] = body
                return 201, {}
            if method == "GET":
                if rel not in self.dirs:
                    return 404, None
                children = [{"path": p, "name": p.rsplit("/", 1)[-1], "type": "file"}
                            for p in self.files if p.rsplit("/", 1)[0] == rel]
                children += [{"path": d, "name": d.rsplit("/", 1)[-1], "type": "directory"}
                             for d in self.dirs if d.rsplit("/", 1)[0] == rel and d != rel]
                return 200, {"type": "directory", "content": children}
            if method == "DELETE":
                if rel in self.dirs:
                    if any(p.startswith(rel + "/") for p in [*self.files, *self.dirs]):
                        return 400, {"message": "Directory not empty"}
                    self.dirs.discard(rel)
                else:
                    self.files.pop(rel, None)
                return 204, None
        if rest == "sessions" and method == "POST":
            self.sessions["s1"] = body
            return 201, {"id": "s1", "kernel": {"id": "k1", "name": body["kernel"]["name"]}}
        if rest.startswith("sessions/") and method == "DELETE":
            self.sessions.pop(rest.split("/")[1], None)
            return 204, None
        if rest == "kernels/k1/interrupt":
            self.interrupted += 1
            return 204, None
        raise AssertionError(f"unexpected {method} {url}")

    def ws(self, url, headers):
        assert url == "wss://jupyter.example.org/user/iguide-agent-test/api/kernels/k1/channels"
        assert headers == {"Authorization": f"token {TOKEN}"}
        self.kernel = FakeKernel(self)
        return self.kernel

    def factory(self, url, user, token):
        return hubmod.Hub(url, user, token, http=self.http, ws_connect=self.ws, sleep=lambda s: None)


def ctx(**kw):
    return plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True,
                               handles={"single_loop": True}, **kw)


def notebook(cells):
    nb = json.loads(json.dumps(nbp.EMPTY))
    nb["cells"] = [nbp.new_cell(kind, src) for kind, src in cells]
    ws = session_workspace_dir(SESSION)
    nbp.save(ws / "analysis.ipynb", nb)
    return ws


def tool(fake, files=None):
    (t,) = pj.make_platform_jupyter_tools(SESSION, files, hub_factory=fake.factory)
    return t


def run(fake, **args):
    return json.loads(tool(fake).invoke({"path": "analysis.ipynb", **args}))


def test_off_unless_the_deployment_configured_the_hub(monkeypatch):
    assert pj.PLUGIN.when(ctx())
    assert not pj.PLUGIN.when(plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True)), \
        "a new capability is the single loop's"
    for name in ("AGENT_PLATFORM_JUPYTER_URL", "AGENT_PLATFORM_JUPYTER_USER",
                 "AGENT_PLATFORM_JUPYTER_TOKEN"):
        with monkeypatch.context() as m:
            m.delenv(name)
            assert not pj.PLUGIN.when(ctx()) and pj.make_platform_jupyter_tools(SESSION) == []
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", "http://jupyter.example.org")
    assert pj.settings() is None, "the token is never sent in clear"


def test_a_run_uploads_executes_brings_the_outputs_back_and_cleans_up():
    ws = notebook([("markdown", "# Title"),
                   ("code", "import csv\nrows = list(csv.reader(open('data.csv')))\nprint(len(rows))"),
                   ("code", "x = 6\nx * 7")])
    (ws / "data.csv").write_text("a,b\n1,2\n")
    (ws / "unrelated.csv").write_text("z\n")
    fake = FakeHub()
    got = run(fake)
    assert got["ok"] is True and got["error"] is None
    assert [c["index"] for c in got["ran"]] == [1, 2]
    assert got["uploaded"] == ["data.csv"], "only the files the cells name"
    assert got["kernel"] == "python3" and "iguide-agent-test" in got["where"]
    saved = nbp.load(ws / "analysis.ipynb")
    assert saved["cells"][1]["outputs"][0]["text"] == ["2\n"], "another client's message is not ours"
    assert saved["cells"][2]["outputs"][0]["data"]["text/plain"] == "42"
    assert saved["cells"][2]["execution_count"] == 2
    assert got["cleanup"] == {"removed": True}
    assert not fake.files and fake.dirs == {pj.REMOTE_ROOT} and not fake.sessions
    assert fake.kernel.closed
    book = got["notebook"]
    assert book["filename"] == "analysis.ipynb" and book["file_id"].startswith("file_")
    assert book["download_url"].endswith(f"/{book['file_id']}/download")


def test_the_uploaded_notebook_has_no_earlier_outputs():
    ws = notebook([("code", "1 + 1")])
    nb = nbp.load(ws / "analysis.ipynb")
    nb["cells"][0]["outputs"] = [{"output_type": "stream", "name": "stdout", "text": ["stale\n"]}]
    nbp.save(ws / "analysis.ipynb", nb)
    fake = FakeHub()
    seen = {}
    real = fake.http

    def spy(method, url, body):
        if method == "PUT" and url.endswith("analysis.ipynb"):
            seen["nb"] = body["content"]
        return real(method, url, body)

    fake.http = spy
    assert run(fake)["ok"]
    assert seen["nb"]["cells"][0]["outputs"] == []


def test_the_first_error_stops_the_run_and_names_its_cell():
    ws = notebook([("code", "a = 1"), ("code", "1 / 0"), ("code", "print('never')")])
    got = run(FakeHub())
    assert got["ok"] is False
    assert got["error"]["cell"] == 1 and got["error"]["ename"] == "ZeroDivisionError"
    assert [c["index"] for c in got["ran"]] == [0, 1]
    assert nbp.load(ws / "analysis.ipynb")["cells"][2]["outputs"] == []


def test_a_cell_past_its_time_is_interrupted_and_reported():
    notebook([("code", "x = 1"), ("code", "HANG = True"), ("code", "x")])
    fake = FakeHub()
    got = run(fake, timeout_seconds=30)
    assert got["ok"] is False and got["timed_out"]["cell"] == 1
    assert fake.interrupted == 1 and got["cleanup"] == {"removed": True}


def test_a_stopped_server_is_started_first():
    notebook([("code", "2 + 2")])
    fake = FakeHub(running=False)
    assert run(fake)["ok"]
    assert ("POST", f"{URL}/hub/api/users/iguide-agent-test/server") in fake.calls


def test_the_token_never_reaches_the_result():
    notebook([("code", "2 + 2")])
    got = run(FakeHub(echo_token_on="api/sessions"))
    text = json.dumps(got)
    assert got["ok"] is False and "hub_error" in got
    assert TOKEN not in text and "[token]" in text
    assert got["cleanup"]["removed"] is True, "what was uploaded is removed after a failure too"


def test_the_token_goes_in_a_header_with_redirects_off(monkeypatch):
    import requests

    seen = {}

    class Resp:
        status_code, content = 200, b"{}"

        def json(self):
            return {}

    def fake_request(method, url, **kw):
        seen.update(kw, url=url)
        return Resp()

    monkeypatch.setattr(requests, "request", fake_request)
    hubmod.Hub(URL, "iguide-agent-test", TOKEN).request("GET", f"{URL}/hub/api/users/x")
    assert seen["headers"] == {"Authorization": f"token {TOKEN}"}
    assert seen["allow_redirects"] is False and TOKEN not in seen["url"]


def test_every_run_asks_the_user_first():
    decision = pj.PLUGIN.before_tool({"name": pj.TOOL, "args": {"path": "analysis.ipynb", "upto": 3}},
                                     ctx())
    assert decision.verdict == "ask"
    assert "analysis.ipynb" in decision.reason and "up to cell 3" in decision.reason
    assert "jupyter.example.org" in decision.reason and TOKEN not in decision.reason
    assert pj.PLUGIN.before_tool({"name": "notebook_run", "args": {}}, ctx()) is None
    assert not pj.PLUGIN.flags[pj.TOOL].idempotent


def test_a_no_secrets_agent_refuses_to_hold_the_hub_token():
    from api import internal_routes

    assert "AGENT_PLATFORM_JUPYTER_TOKEN" in internal_routes.SECRET_NAMES


def test_a_missing_notebook_names_how_to_get_one():
    session_workspace_dir(SESSION)
    got = run(FakeHub())
    assert got["ok"] is False and "notebook_read" in got["error"]
