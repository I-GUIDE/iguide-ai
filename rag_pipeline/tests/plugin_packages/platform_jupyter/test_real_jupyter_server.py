"""The platform_jupyter plugin against a real ``jupyter_server`` with token auth (stage 193.1).

A hub is two things to the plugin: its user API (start the account's server, say where it is) and
the account's single-user server (contents, sessions, kernels, the kernel websocket). The second
is the standard ``jupyter_server`` a hub spawns, so it runs here for real, on loopback, under the
URL prefix a hub gives it (``/user/<name>/``) and with a token as a hub's single-user server
checks one. Only the user API is stubbed: ``ensure_server`` reports this server as ready.

Skipped when ``jupyter_server`` or ``ipykernel`` is not installed (neither is in the agent's
image); ``pip install jupyter_server ipykernel`` runs it. It touches no network: the server listens
on 127.0.0.1, and its trash is a directory of the test's own (``XDG_DATA_HOME``)."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time

import pytest

pytest.importorskip("jupyter_server")
pytest.importorskip("ipykernel")
requests = pytest.importorskip("requests")

from agent_runtime.code_execution import session_workspace_dir  # noqa: E402
from agent_runtime.plugins.packages import notebook as nbp  # noqa: E402
from agent_runtime.plugins.packages import platform_jupyter as pj  # noqa: E402
from agent_runtime.plugins.packages.platform_jupyter import hub as hubmod  # noqa: E402

from .test_platform_jupyter import SESSION, store  # noqa: E402,F401 - the same file store and env

TOKEN = "real-server-token-456"
USER = "iguide-agent-test"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server(tmp_path, monkeypatch):
    root, xdg = tmp_path / "home", tmp_path / "xdg"
    root.mkdir()
    xdg.mkdir()
    port = _free_port()
    base = f"/user/{USER}/"
    env = {**os.environ, "XDG_DATA_HOME": str(xdg), "JUPYTER_RUNTIME_DIR": str(tmp_path / "rt"),
           "JUPYTER_CONFIG_DIR": str(tmp_path / "cfg"), "JUPYTER_DATA_DIR": str(tmp_path / "data"),
           "IPYTHONDIR": str(tmp_path / "ipy"), "NO_PROXY": "127.0.0.1,localhost",
           "no_proxy": "127.0.0.1,localhost"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "jupyter_server", "--no-browser", "--ip=127.0.0.1", f"--port={port}",
         f"--ServerApp.root_dir={root}", f"--ServerApp.base_url={base}",
         f"--IdentityProvider.token={TOKEN}", "--ServerApp.port_retries=0", "--allow-root"],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    url = f"http://127.0.0.1:{port}{base}"
    deadline = time.monotonic() + 60
    while True:
        try:
            if requests.get(f"{url}api/status", headers={"Authorization": f"token {TOKEN}"},
                            timeout=2, proxies={"http": None, "https": None}).ok:
                break
        except requests.RequestException:
            pass
        if proc.poll() is not None or time.monotonic() > deadline:
            proc.kill()
            pytest.fail("jupyter_server did not start: " + proc.stderr.read().decode()[-2000:])
        time.sleep(0.3)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_TOKEN", TOKEN)
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_USER", USER)
    try:
        yield {"url": url, "root": root, "trash": xdg / "Trash"}
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()


def _factory(server_url):
    class LocalHub(hubmod.Hub):
        """The real server; only the hub's user API is stubbed."""

        def ensure_server(self, timeout_s: float = 180) -> str:
            self.server_url = server_url
            return server_url

    return lambda url, user, token: LocalHub(url, user, token)


def _write(cells, kernelspec=None):
    nb = json.loads(json.dumps(nbp.EMPTY))
    nb["cells"] = [nbp.new_cell(kind, src) for kind, src in cells]
    if kernelspec:
        nb["metadata"]["kernelspec"] = kernelspec
    ws = session_workspace_dir(SESSION)
    nbp.save(ws / "analysis.ipynb", nb)
    return ws


def _run(server, **args):
    tool = {t.name: t for t in pj.make_platform_jupyter_tools(SESSION, None, hub_factory=_factory(server["url"]))}[pj.TOOL]
    return json.loads(tool.invoke({"path": "analysis.ipynb", **args}))


def _left(server):
    tests = server["root"] / pj.REMOTE_ROOT
    return sorted(str(p.relative_to(server["root"])) for p in tests.rglob("*")) if tests.exists() else []


def _trashed(server):
    files = server["trash"] / "files"
    return sorted(p.name for p in files.iterdir()) if files.exists() else []


def test_a_notebook_runs_on_a_real_server_and_leaves_nothing(server):
    ws = _write([
        ("markdown", "# On the hub"),
        ("code", "import csv\nrows = list(csv.reader(open('data.csv')))\nprint(len(rows))"),
        ("code", "import os\nos.makedirs('.cache', exist_ok=True)\n"
                 "open('.cache/tiles.bin', 'w').write('x')\nopen('result.txt', 'w').write('y')\n"
                 "%time z = sum(range(10))"),
        ("code", "from IPython.display import display, update_display\n"
                 "display('0%', display_id='bar')\nupdate_display('100%', display_id='bar')"),
        ("code", "6 * 7"),
    ])
    (ws / "data.csv").write_text("a,b\n1,2\n")
    got = _run(server)
    assert got["ok"] is True, got
    assert got["uploaded"] == ["data.csv"]
    saved = nbp.load(ws / "analysis.ipynb")
    assert saved["cells"][1]["outputs"][0]["text"] == ["2\n"]
    assert any("Wall time" in "".join(o.get("text", [])) for o in saved["cells"][2]["outputs"]), \
        "a real IPython kernel runs the magic the sandbox's runner skips"
    shown = [o for o in saved["cells"][3]["outputs"] if o["output_type"] == "display_data"]
    assert [o["data"]["text/plain"] for o in shown] == ["'100%'"], "updated in place"
    assert saved["cells"][4]["outputs"][0]["data"]["text/plain"] == "42"
    assert [c["execution_count"] for c in saved["cells"] if c["cell_type"] == "code"] == [1, 2, 3, 4]
    assert got["cleanup"] == {"removed": True, "via": "kernel"}
    assert _left(server) == [] and _trashed(server) == [], "nothing left, hidden or in the trash"


def test_the_contents_api_alone_would_have_left_the_files_in_the_trash(server):
    """What the fake did not show before 193.1: a DELETE through the contents API moves a file to
    the account's trash, and a hidden file cannot be deleted through it at all."""
    hub = _factory(server["url"])(os.environ["AGENT_PLATFORM_JUPYTER_URL"], USER, TOKEN)
    hub.ensure_server()
    hub.make_dir("probe")
    hub.put_notebook("probe/n.ipynb", json.loads(json.dumps(nbp.EMPTY)))
    assert (server["root"] / "probe/.ipynb_checkpoints/n-checkpoint.ipynb").exists(), \
        "the server writes a hidden checkpoint beside every notebook it saves"
    with pytest.raises(hubmod.HubError, match="HTTP 400"):
        hub.request("DELETE", hub._contents("probe/.ipynb_checkpoints/n-checkpoint.ipynb"), ok=(204,))
    assert hub.delete("probe/n.ipynb")
    assert _trashed(server) == ["n.ipynb"], "deleted means moved to the trash"


def test_an_error_stops_the_run_and_the_kernel_still_cleans_up(server):
    ws = _write([("code", "a = 1"), ("code", "open('x.txt','w').write('1')\n1 / 0"), ("code", "print('never')")])
    got = _run(server)
    assert got["ok"] is False and got["error"]["cell"] == 1
    assert got["error"]["ename"] == "ZeroDivisionError"
    assert nbp.load(ws / "analysis.ipynb")["cells"][2]["outputs"] == []
    assert got["cleanup"] == {"removed": True, "via": "kernel"} and _left(server) == []


def test_a_cell_past_its_time_is_interrupted_on_a_real_kernel(server):
    _write([("code", "import time\nprint('start', flush=True)\ntime.sleep(300)"), ("code", "1")])
    got = _run(server, timeout_seconds=30)
    assert got["timed_out"]["cell"] == 0
    assert got["cleanup"] == {"removed": True, "via": "kernel"} and _left(server) == []
    assert _trashed(server) == []


def test_a_kernel_the_server_lacks_names_the_ones_it_has(server):
    _write([("code", "1")], kernelspec={"name": "python3-gis", "display_name": "GIS", "language": "python"})
    got = _run(server)
    assert "python3-gis" in got["hub_error"] and "python3" in got["hub_error"].split("it has")[1]
    assert _left(server) == []


# --- stage 335: transfers stream, so the limit can be 5 GB --------------------------------------

def test_a_file_goes_up_in_pieces_and_comes_back_streamed(server, tmp_path, monkeypatch):
    monkeypatch.setattr(hubmod, "CHUNK_BYTES", 2 ** 20)      # 5.5 MB -> six pieces
    data = os.urandom(5 * 2 ** 20 + 12345)
    src = tmp_path / "big.bin"
    src.write_bytes(data)
    hub = _factory(server["url"])(os.environ["AGENT_PLATFORM_JUPYTER_URL"], USER, TOKEN)
    hub.ensure_server()
    hub.make_dir("xfer")
    assert hub.put_path("xfer/big.bin", src) == len(data)
    assert (server["root"] / "xfer/big.bin").read_bytes() == data
    back = tmp_path / "out" / "big.bin"
    assert hub.download("xfer/big.bin", back) == len(data)
    assert back.read_bytes() == data
    assert not back.with_name("big.bin.part").exists()


def test_a_download_that_would_fill_the_disk_is_refused(server, tmp_path, monkeypatch):
    import shutil as _sh
    hub = _factory(server["url"])(os.environ["AGENT_PLATFORM_JUPYTER_URL"], USER, TOKEN)
    hub.ensure_server()
    hub.put_file("small.bin", b"x" * 1000)
    monkeypatch.setattr(hubmod.shutil, "disk_usage",
                        lambda p: _sh._ntuple_diskusage(10 ** 12, 10 ** 12, hubmod.DISK_RESERVE_BYTES))
    dest = tmp_path / "small.bin"
    with pytest.raises(hubmod.HubError, match="free"):
        hub.download("small.bin", dest)
    assert not dest.exists() and not dest.with_name("small.bin.part").exists()


def test_stop_ends_a_download_and_leaves_nothing(server, tmp_path):
    from agent_runtime import turn_control

    (server["root"] / "big.bin").write_bytes(os.urandom(3 * 2 ** 20))
    hub = _factory(server["url"])("", USER, TOKEN)
    hub.ensure_server()
    turn = turn_control.begin(None)
    turn_control.request_cancel(turn.id, None)
    with turn_control.bound(turn), pytest.raises(turn_control.TurnCancelled):
        hub.download("big.bin", tmp_path / "got" / "big.bin")
    turn_control.end(turn)
    assert not list((tmp_path / "got").iterdir())


def test_a_missing_file_is_a_hub_error_and_leaves_nothing(server, tmp_path):
    hub = _factory(server["url"])(os.environ["AGENT_PLATFORM_JUPYTER_URL"], USER, TOKEN)
    hub.ensure_server()
    dest = tmp_path / "nothing.bin"
    with pytest.raises(hubmod.HubError, match="HTTP 404"):
        hub.download("nothing.bin", dest)
    assert not dest.exists() and not dest.with_name("nothing.bin.part").exists()

