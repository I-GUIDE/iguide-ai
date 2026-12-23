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

from agent_runtime import file_store, identity, plugins, turn_control
from agent_runtime.code_execution import session_workspace_dir
from agent_runtime.plugins.packages import notebook as nbp
from agent_runtime.plugins.packages import platform_jupyter as pj
from agent_runtime.plugins.packages.notebook import protocol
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
    user = identity.set_user(identity.User(id="alice", role=4))
    session = file_store.set_session(SESSION)
    yield tmp_path
    file_store.reset_session(session)
    identity.reset_user(user)


HOME = "/home/jovyan"


class FakeKernel:
    """The kernel channel: each execute_request runs in one namespace, answered with stream,
    execute_result or error, execute_reply and idle, plus one message for another client.

    The host's own silent requests are answered as an IPython kernel would on the hub's disk: the
    working directory is the notebook's folder under the server's root, ``shutil.rmtree`` of it
    removes everything there (hidden files included), and user expressions are evaluated. A
    ``language="r"`` kernel cannot evaluate Python expressions. ``HANG`` in a cell never answers;
    ``WEDGE`` also leaves the kernel deaf to everything until it is restarted. The user presses Stop
    while a cell with ``STOP`` in it runs."""

    def __init__(self, hub):
        self.hub = hub
        # The kernel's working directory is the notebook's: open() reads the uploaded files.
        folder = self.folder = hub.sessions["s1"]["path"].rsplit("/", 1)[0]

        def _open(name, *a, **kw):
            body = hub.files[f"{folder}/{name}"]
            return io.StringIO(base64.b64decode(body["content"]).decode())

        def _hide(name):                            # a cell writing a hidden file
            hub.files[f"{folder}/{name}"] = {"type": "file", "content": ""}

        self.ns: dict = {"open": _open, "hide": _hide}
        self.queue: list = []
        self.count = 0
        self.closed = False

    def _msg(self, parent, kind, content):
        return json.dumps({"header": {"msg_type": kind}, "parent_header": {"msg_id": parent},
                           "content": content})

    def _silent(self, mid, req):
        code, exprs = req["content"]["code"], req["content"]["user_expressions"]
        here = f"{HOME}/{self.folder}"
        assert req["content"]["silent"] and not req["content"]["store_history"]
        if self.hub.language == "python" and "rmtree" in code:
            assert repr(here) in code, code
            self.hub.wipe(self.folder)
        answers = {}
        for name, expr in exprs.items():
            if self.hub.language != "python":
                answers[name] = {"status": "error", "ename": "SyntaxError"}
            elif "getcwd" in expr:
                answers[name] = {"status": "ok", "data": {"text/plain": repr(here)}}
            elif "exists" in expr:
                left = self.hub.under(self.folder)
                answers[name] = {"status": "ok", "data": {"text/plain": repr(bool(left))}}
        self.queue.append(self._msg(mid, "execute_reply", {"status": "ok", "user_expressions": answers}))
        self.queue.append(self._msg(mid, "status", {"execution_state": "idle"}))

    def send(self, raw):
        req = json.loads(raw)
        assert req["header"]["msg_type"] == "execute_request" and req["channel"] == "shell"
        mid, code = req["header"]["msg_id"], req["content"]["code"]
        if self.hub.wedged:
            return
        if self.hub.abort_next:
            # ipykernel, after an interrupted cell under stop_on_error: the next request is
            # answered "aborted" without running.
            self.hub.abort_next = False
            self.queue.append(self._msg(mid, "execute_reply", {"status": "aborted"}))
            self.queue.append(self._msg(mid, "status", {"execution_state": "idle"}))
            return
        if req["content"]["silent"]:
            return self._silent(mid, req)
        if "WEDGE" in code:
            self.hub.wedged = True
            return
        if "STOP" in code:
            turn_control.current().event.set()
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


def _hidden(rel):
    return any(part.startswith(".") for part in rel.split("/"))


class FakeHub:
    """The hub and the account's server, as jupyter_server 2.x answers: a notebook PUT also writes
    its ``.ipynb_checkpoints`` copy, a listing omits hidden files, DELETE of a hidden path is a
    400, and DELETE moves files to the trash (``delete_to_trash``, the default)."""

    def __init__(self, *, running=True, echo_token_on=None, language="python"):
        self.running = running
        self.files: dict = {}
        self.dirs: set = set()
        self.trash: list = []
        self.sessions: dict = {}
        self.calls: list = []
        self.kernel = None
        self.interrupted = 0
        self.restarted = 0
        self.wedged = False
        self.abort_next = False
        self.language = language
        self.echo_token_on = echo_token_on

    def under(self, folder):
        return [p for p in [*self.files, *self.dirs] if p == folder or p.startswith(folder + "/")]

    def wipe(self, folder):
        for p in self.under(folder):
            self.files.pop(p, None)
            self.dirs.discard(p)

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
                    if body["type"] == "notebook":
                        folder, name = rel.rsplit("/", 1)
                        stem = name.rsplit(".", 1)[0]
                        self.files[f"{folder}/.ipynb_checkpoints/{stem}-checkpoint.ipynb"] = body
                return 201, {}
            if method == "GET":
                if rel in self.files:
                    return 200, {"type": "file"}
                if rel not in self.dirs:
                    return 404, {"message": f"file or directory '/{rel}' does not exist", "reason": None}
                children = [{"path": p, "name": p.rsplit("/", 1)[-1], "type": "file"}
                            for p in self.files if p.rsplit("/", 1)[0] == rel and not _hidden(p)]
                children += [{"path": d, "name": d.rsplit("/", 1)[-1], "type": "directory"}
                             for d in self.dirs if d.rsplit("/", 1)[0] == rel and d != rel
                             and not _hidden(d)]
                return 200, {"type": "directory", "content": children}
            if method == "DELETE":
                if _hidden(rel):
                    return 400, {"message": f"Cannot delete file or directory '{rel}'"}
                if rel not in self.files and rel not in self.dirs:
                    return 404, {"message": f"file or directory '/{rel}' does not exist", "reason": None}
                for p in self.under(rel) if rel in self.dirs else [rel]:
                    self.trash.append(p)            # send2trash: moved, not deleted
                if rel in self.dirs:
                    self.wipe(rel)
                else:
                    self.files.pop(rel, None)
                return 204, None
        if rest == "sessions" and method == "POST":
            if body["kernel"]["name"] not in ("python3", "ir"):
                return 501, {"message": f"The '{body['kernel']['name']}' kernel is not available."}
            self.sessions["s1"] = body
            return 201, {"id": "s1", "kernel": {"id": "k1", "name": body["kernel"]["name"]}}
        if rest.startswith("sessions/") and method == "DELETE":
            self.sessions.pop(rest.split("/")[1], None)
            return 204, None
        if rest == "kernels/k1/interrupt":
            self.interrupted += 1
            self.abort_next = True
            return 204, None
        if rest == "kernels/k1/restart" and method == "POST":
            self.restarted += 1
            self.wedged = False
            return 200, {"id": "k1"}
        if rest == "kernelspecs":
            return 200, {"default": "python3", "kernelspecs": {"python3": {}, "ir": {}}}
        raise AssertionError(f"unexpected {method} {url}")

    def ws(self, url, headers):
        assert url == "wss://jupyter.example.org/user/iguide-agent-test/api/kernels/k1/channels?session_id=s1"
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
    # The test tool by name: in dev and local mode the plugin also binds the hub's file tools (193.4).
    return {x.name: x for x in pj.make_platform_jupyter_tools(SESSION, files, hub_factory=fake.factory)}[pj.TOOL]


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
    assert got["cleanup"] == {"removed": True, "via": "kernel"}
    assert not fake.files and fake.dirs == {pj.REMOTE_ROOT} and not fake.sessions
    assert not fake.trash, "nothing went to the server's trash"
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
    assert fake.interrupted == 1 and got["cleanup"] == {"removed": True, "via": "kernel"}


def test_stop_interrupts_the_cell_keeps_what_ran_and_cleans_up():
    ws = notebook([("code", "print(1)"), ("code", "HANG = 'STOP'"), ("code", "print('never')")])
    fake = FakeHub()
    with turn_control.bound(turn_control.begin(None)):
        got = run(fake)
    assert got["ok"] is False and "timed_out" not in got
    assert got["error"] == {"cell": 1, "ename": "Stopped", "evalue": turn_control.STOPPED}
    assert [c["index"] for c in got["ran"]] == [0, 1]
    assert nbp.load(ws / "analysis.ipynb")["cells"][0]["outputs"][0]["text"] == ["1\n"]
    assert fake.interrupted == 1 and got["cleanup"] == {"removed": True, "via": "kernel"}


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


# --- checked against JupyterHub 6.2 and jupyter_server 2.21 (stage 193.1) ----------------------

def test_cleanup_leaves_nothing_in_the_trash_or_hidden():
    """jupyter_server's DELETE sends files to the trash by default and refuses hidden paths, among
    them the .ipynb_checkpoints it writes beside every notebook it saves. The run's directory is
    removed from inside its kernel instead."""
    notebook([("code", "hide('.cache/tiles.bin')\n1")])
    fake = FakeHub()
    got = run(fake)
    assert got["ok"] and got["cleanup"] == {"removed": True, "via": "kernel"}
    assert [p for p in fake.files if p.startswith(pj.REMOTE_ROOT + "/")] == [], fake.files
    assert fake.trash == []


def test_a_kernel_that_cannot_clean_up_falls_back_to_the_contents_api_and_says_so():
    notebook([("code", "1")])
    fake = FakeHub(language="r")
    got = run(fake)
    assert got["cleanup"]["via"] == "contents API" and "trash" in got["cleanup"]["note"]
    assert fake.trash, "what the note says: the server moved the files to its trash"


def test_a_wedged_kernel_is_restarted_to_clean_up():
    notebook([("code", "WEDGE = 1")])
    fake = FakeHub()
    got = run(fake, timeout_seconds=30)
    assert got["timed_out"]["cell"] == 0
    assert fake.restarted == 1 and got["cleanup"] == {"removed": True, "via": "kernel"}
    assert not [p for p in fake.files if p.startswith(pj.REMOTE_ROOT + "/")] and not fake.trash


def _hub_api(models, posts=None, post_status=202, post_body=None):
    """An http stub for the hub's user API only: GET answers the next model in turn."""
    seq = list(models)

    def http(method, url, body):
        if method == "POST":
            (posts if posts is not None else []).append(url)
            return post_status, post_body
        return 200, seq.pop(0) if len(seq) > 1 else seq[0]
    return http


def test_the_server_url_is_joined_to_the_hubs_origin_not_its_base_path():
    """The server model's url already carries the hub's base path (/jupyter/user/<u>/)."""
    http = _hub_api([{"servers": {"": {"ready": True, "url": "/jupyter/user/u/"}}}])
    hub = hubmod.Hub("https://example.org/jupyter", "u", TOKEN, http=http, sleep=lambda s: None)
    assert hub.ensure_server(5) == "https://example.org/jupyter/user/u/"


def test_a_server_on_another_host_is_refused():
    http = _hub_api([{"servers": {"": {"ready": True, "url": "/user/u/",
                                       "full_url": "https://u.users.example.org/user/u/"}}}])
    hub = hubmod.Hub("https://example.org", "u", TOKEN, http=http, sleep=lambda s: None)
    with pytest.raises(hubmod.HubError, match="own host"):
        hub.ensure_server(5)


def test_a_failed_spawn_is_reported_at_once():
    """Started, then gone from the user's servers, not pending: the spawner gave up."""
    naps, posts = [], []
    http = _hub_api([{"servers": {}}, {"servers": {"": {"pending": "spawn", "ready": False}}},
                     {"servers": {}}], posts=posts)
    hub = hubmod.Hub("https://example.org", "u", TOKEN, http=http, sleep=naps.append)
    with pytest.raises(hubmod.HubError, match="failed to start"):
        hub.ensure_server(300)
    assert len(posts) == 1 and len(naps) <= 2


def test_a_refused_start_says_why():
    """POST .../server answers 201 or 202; a 400 is a refusal, not 'already running' (the tool
    posts only when the server is neither ready nor pending)."""
    http = _hub_api([{"servers": {}}], post_status=400, post_body={"message": "bad user_options"})
    hub = hubmod.Hub("https://example.org", "u", TOKEN, http=http, sleep=lambda s: None)
    with pytest.raises(hubmod.HubError, match="bad user_options"):
        hub.ensure_server(0.2)


def test_a_kernel_the_hub_lacks_names_the_ones_it_has():
    ws = notebook([("code", "1")])
    nb = nbp.load(ws / "analysis.ipynb")
    nb["metadata"]["kernelspec"] = {"name": "python3-gis", "display_name": "GIS", "language": "python"}
    nbp.save(ws / "analysis.ipynb", nb)
    fake = FakeHub()
    got = run(fake)
    assert "python3-gis" in got["hub_error"] and "['ir', 'python3']" in got["hub_error"]
    assert not fake.files and not fake.trash, "found before anything was uploaded"


class Script:
    """A kernel channel that answers one request with the messages a test scripts."""

    def __init__(self, frames):
        self.frames, self.sent = frames, None

    def send(self, raw):
        self.sent = json.loads(raw)

    def recv(self, timeout=None):
        if not self.frames:
            raise TimeoutError
        frame = self.frames.pop(0)
        return frame(self.sent["header"]["msg_id"]) if callable(frame) else frame


def _m(kind, content):
    return lambda mid: json.dumps({"header": {"msg_type": kind}, "parent_header": {"msg_id": mid},
                                   "content": content})


def _done():
    return [_m("execute_reply", {"status": "ok", "execution_count": 1}),
            _m("status", {"execution_state": "idle"})]


def test_update_display_data_updates_the_display_in_place():
    ws = Script([_m("display_data", {"data": {"text/plain": "0%"}, "metadata": {},
                                     "transient": {"display_id": "bar"}}),
                 _m("update_display_data", {"data": {"text/plain": "100%"}, "metadata": {},
                                            "transient": {"display_id": "bar"}}), *_done()])
    got = hubmod.execute(ws, "x", "s", 5)
    assert got["outputs"] == [{"output_type": "display_data", "data": {"text/plain": "100%"}, "metadata": {}}]


def test_clear_output_with_wait_clears_when_the_next_output_arrives():
    ws = Script([_m("stream", {"name": "stdout", "text": "step 1\n"}),
                 _m("clear_output", {"wait": True}),
                 _m("stream", {"name": "stdout", "text": "step 2\n"}), *_done()])
    got = hubmod.execute(ws, "x", "s", 5)
    assert got["outputs"] == [{"output_type": "stream", "name": "stdout", "text": ["step 2\n"]}]
    ws = Script([_m("stream", {"name": "stdout", "text": "last\n"}),
                 _m("clear_output", {"wait": True}), *_done()])
    assert hubmod.execute(ws, "x", "s", 5)["outputs"][0]["text"] == ["last\n"], \
        "a wait that no output follows clears nothing"


def test_a_binary_frame_is_read_not_fatal():
    """A message with buffers arrives as jupyter_server's binary frame: offsets, JSON, buffers."""
    import struct

    def binary(mid):
        body = json.dumps({"header": {"msg_type": "display_data"}, "parent_header": {"msg_id": mid},
                           "content": {"data": {"text/plain": "widget"}, "metadata": {}}}).encode()
        buf = b"\x00\x01\x02"
        start = 4 + 4 * 2
        return struct.pack("!3I", 2, start, start + len(body)) + body + buf

    ws = Script([binary, *_done()])
    got = hubmod.execute(ws, "x", "s", 5)
    assert got["outputs"][0]["data"] == {"text/plain": "widget"}


def test_execute_reply_before_or_after_idle_both_complete_and_late_output_counts():
    ws = Script([_m("status", {"execution_state": "busy"}),
                 _m("execute_reply", {"status": "ok", "execution_count": 3}),
                 _m("stream", {"name": "stdout", "text": "late\n"}),
                 _m("status", {"execution_state": "idle"})])
    got = hubmod.execute(ws, "x", "s", 5)
    assert got["outputs"][0]["text"] == ["late\n"] and got["execution_count"] == 3
    ws = Script([_m("status", {"execution_state": "idle"}),
                 _m("execute_reply", {"status": "ok", "execution_count": 4})])
    assert hubmod.execute(ws, "x", "s", 5)["execution_count"] == 4


def test_a_timed_out_cell_keeps_its_stream_in_nbformat_shape():
    ws = Script([_m("stream", {"name": "stdout", "text": "a\nb\n"})])
    got = hubmod.execute(ws, "x", "s", 0.2)
    assert got["timed_out"] and got["outputs"][0]["text"] == ["a\n", "b\n"]


def test_stop_ends_the_wait_and_what_comes_after_it_is_not_sent():
    asked = []
    ws = Script([_m("stream", {"name": "stdout", "text": "a\n"})])
    got = hubmod.execute(ws, "x", "s", 600, stop=lambda: asked.append(1) or len(asked) > 5)
    assert got["stopped"] and got["timed_out"] and got["outputs"][0]["text"] == ["a\n"]
    ws = Script(_done())
    assert hubmod.execute(ws, "x", "s", 600, stop=lambda: True)["stopped"] and ws.sent is None


def test_a_wait_that_can_be_stopped_is_as_long_as_any_other():
    waited = []

    class Silent(Script):
        def recv(self, timeout=None):
            waited.append(timeout)
            raise TimeoutError

    got = hubmod.execute(Silent([]), "x", "s", 2.2, stop=lambda: False)
    assert got["timed_out"] and "stopped" not in got
    assert sum(waited) == pytest.approx(2.2, abs=0.1) and max(waited) == protocol.STOP_POLL_S


class Answers:
    """A kernel that answers each request with the next of ``statuses``, or not at all for None."""

    def __init__(self, *statuses):
        self.statuses, self.frames = list(statuses), []

    def send(self, raw):
        status = self.statuses.pop(0) if self.statuses else None
        self.frames = [frame(json.loads(raw)["header"]["msg_id"]) for frame in (
            _m("execute_reply", {"status": status}), _m("status", {"execution_state": "idle"}))] if status else []

    def recv(self, timeout=None):
        if not self.frames:
            raise TimeoutError
        return self.frames.pop(0)


def test_a_kernel_is_interrupted_until_it_answers():
    """One that has not begun with a cell yet lets the first interrupt pass, and runs the cell."""
    interrupts, kernel = [], Answers(None, "aborted", "ok")
    assert protocol.settle(kernel, "s", lambda: interrupts.append(1), 15) is True
    assert len(interrupts) == 2, "and one that answers is left alone"
    assert not kernel.statuses, "an aborted request says that it would abort the next cell too"
    interrupts.clear()
    assert protocol.settle(Answers(), "s", lambda: interrupts.append(1), 15) is False
    assert len(interrupts) == 4


def test_a_closed_socket_is_a_hub_error():
    class Closed:
        def send(self, raw):
            pass

        def recv(self, timeout=None):
            raise ConnectionError("closed")

    with pytest.raises(hubmod.HubError, match="websocket closed"):
        hubmod.execute(Closed(), "x", "s", 5)
