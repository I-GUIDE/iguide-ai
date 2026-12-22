"""Live notebook kernels in the real Docker sandbox (stage 210.1): the container
``DockerCodeExecutor.build_kernel_argv`` starts, and the same container started by the code
execution service (gateway G2) with the agent talking to it over HTTP.

Integration tests: opt in with ``-m integration``. They skip without Docker or without the
sandbox image (``AGENT_CODE_EXEC_IMAGE``, default ``iguide-codeexec``, built from ``sandbox/``,
which installs ipykernel since stage 210). Nothing here touches a network: the containers run with
``--network none``, and the service listens on 127.0.0.1.

Docker mounts the work root by its path on the daemon's host. Where the daemon is not this
machine's (Docker outside of Docker: a socket mounted into a container), a pytest ``tmp_path`` is
not a path the daemon can see, and the tests skip, saying so. Run them there with ``--basetemp``
under a directory both sides mount at the same path, as a deployment does with its work root."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time

import pytest

from agent_runtime import code_execution as ce
from agent_runtime import file_store, identity, live_kernels
from agent_runtime.plugins.packages import notebook as nbp

pytestmark = pytest.mark.integration

SESSION = "conv-docker"
IMAGE = os.getenv("AGENT_CODE_EXEC_IMAGE") or "iguide-codeexec"


def _image_ready() -> bool:
    if not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode == 0


needs_image = pytest.mark.skipif(not _image_ready(), reason=f"no docker, or image {IMAGE} is not built")


def _daemon_sees(path) -> bool:
    """Whether the Docker daemon mounts ``path`` as this process sees it (not, under Docker outside
    of Docker, an empty directory of the same name on the daemon's host)."""
    path.mkdir(parents=True, exist_ok=True)
    (path / ".daemon-probe").write_text("x")
    got = subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{path}:/probe:ro",
                          IMAGE, "test", "-f", "/probe/.daemon-probe"], capture_output=True)
    return got.returncode == 0


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    if _image_ready() and not _daemon_sees(tmp_path):
        pytest.skip(f"the Docker daemon cannot see {tmp_path} (Docker outside of Docker?): "
                    "run with --basetemp under a path both sides mount at the same place")
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_PUBLIC_BASE_URL", "")
    monkeypatch.delenv("UPLOAD_FOLDER", raising=False)
    user = identity.set_user(identity.User(id="alice", role=4))
    session = file_store.set_session(SESSION)
    yield tmp_path
    live_kernels.shutdown_all()
    file_store.reset_session(session)
    identity.reset_user(user)


def _containers() -> list:
    out = subprocess.run(["docker", "ps", "-q", "--filter", "name=agentkernel_"],
                         capture_output=True, text=True).stdout
    return out.split()


def _exercise(executor) -> dict:
    """One notebook through the kernel: state across calls, a magic, a shell line, files both ways
    between its folder and the conversation's, no network, a timed-out cell interrupted, restart and
    shutdown."""
    t = {x.name: x for x in nbp.make_notebook_tools(SESSION, None, executor=executor)}
    others = set(_containers())          # another process's kernels are not this test's

    def call(name, **args):
        return json.loads(t[name].invoke(args))

    for src in ["import pandas as pd\ndf = pd.DataFrame({'a': [1, 2, 3]})", "df['a'].sum()",
                "%time s = df['a'].mean()\nprint('mean', s)", "!echo shell-in-container",
                "df.to_csv('out.csv')", "import urllib.request\nurllib.request.urlopen('https://pypi.org', timeout=5)",
                "import time\ntime.sleep(300)", "int(s)",
                "import matplotlib.pyplot as plt\nplt.plot([1, 2, 3])\nplt.show()",
                "!cat given.txt && rm given.txt && ln -s /etc/hostname link.txt"]:
        assert call("notebook_edit", path="a.ipynb", action="insert", source=src)["ok"]
    timings = {}
    t0 = time.monotonic()
    first = call("notebook_execute", path="a.ipynb", cells="0")
    timings["first_call_s"] = round(time.monotonic() - t0, 1)
    assert first["ok"] and first["kernel"]["backend"] == "docker", first
    t0 = time.monotonic()
    second = call("notebook_execute", path="a.ipynb", cells="1")
    timings["second_call_s"] = round(time.monotonic() - t0, 1)
    assert second["ran"][0]["outputs"][0]["text"] in ("6", "np.int64(6)"), "df survived between calls"
    rest = call("notebook_execute", path="a.ipynb", cells="2-4")
    text = " ".join(o.get("text", "") for c in rest["ran"] for o in c["outputs"])
    assert "Wall time" in text and "shell-in-container" in text, rest
    assert [f["filename"] for f in rest["files"]] == ["out.csv"]
    ws = ce.session_workspace_dir(SESSION)
    assert (ws / "out.csv").is_file(), "carried into the conversation's folder"
    net = call("notebook_execute", path="a.ipynb", cells="5")
    assert net["error"] and net["error"]["ename"] in ("URLError", "OSError", "gaierror"), \
        f"the kernel's container has no network: {net['error']}"
    t0 = time.monotonic()
    slow = call("notebook_execute", path="a.ipynb", cells="6", timeout_seconds=15)
    timings["timeout_call_s"] = round(time.monotonic() - t0, 1)
    assert slow["timed_out"]["cell"] == 6 and any("interrupted" in n for n in slow["notes"]), slow
    assert call("notebook_execute", path="a.ipynb", cells="7")["ran"][0]["outputs"][0]["text"] == "2", \
        "the interrupted kernel kept s"
    plot = call("notebook_execute", path="a.ipynb", cells="8")
    assert any("image" in o for o in plot["ran"][0]["outputs"]), \
        f"a figure reaches the notebook from the container's kernel: {plot['ran'][0]['outputs']}"
    (ws / "given.txt").write_text("from another tool")
    given = call("notebook_execute", path="a.ipynb", cells="9")
    assert "from another tool" in str(given["ran"][0]["outputs"]), given
    assert not (ws / "given.txt").exists() and not os.path.lexists(ws / "link.txt")
    t0 = time.monotonic()
    assert "restarted" in call("notebook_kernel", path="a.ipynb", action="restart")["note"]
    timings["restart_s"] = round(time.monotonic() - t0, 1)
    assert call("notebook_execute", path="a.ipynb", cells="7")["error"]["ename"] == "NameError"
    assert set(_containers()) - others, "the kernel's container is running"
    call("notebook_kernel", path="a.ipynb", action="shutdown")
    for _ in range(30):
        if not set(_containers()) - others:
            break
        time.sleep(0.5)
    assert not set(_containers()) - others, "shutdown removes the container (--rm)"
    assert not list(ws.parent.glob("agentws_kernel_*")), "and the kernel's folder"
    return timings


@needs_image
def test_a_live_kernel_in_the_docker_sandbox():
    timings = _exercise(ce.DockerCodeExecutor(image=IMAGE))
    print("docker timings", timings)


@needs_image
def test_a_live_kernel_through_the_code_execution_service(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "AGENT_CODE_EXEC_IMAGE": IMAGE, "CODE_EXEC_PORT": str(port),
           "AGENT_CODE_EXEC_WORK_ROOT": str(tmp_path / "work")}
    proc = subprocess.Popen([sys.executable, "-m", "gateway.code_exec"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    url = f"http://127.0.0.1:{port}"
    try:
        import requests

        for _ in range(100):
            try:
                if requests.get(f"{url}/health", timeout=1, proxies={"http": None}).ok:
                    break
            except requests.RequestException:
                time.sleep(0.2)
        else:
            pytest.fail("the service did not start: " + proc.stderr.read().decode()[-2000:])
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
        timings = _exercise(ce.ServiceCodeExecutor(url=url, image=IMAGE))
        print("service timings", timings)
    finally:
        proc.terminate()
        proc.wait(10)
