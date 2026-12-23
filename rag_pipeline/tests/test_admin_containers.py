"""The containers that the host starts beside users' code (stage 353, ``agent_runtime/admin_containers.py``).

Under test: what each of them is given, and that none has a network, a capability or root; the same
result, Stop, time limit and clearing up whether the agent starts them or the code execution service
does, with a stand-in for Docker that starts real processes; what the service refuses; and that a
container which could not be started is never taken for a verdict."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import requests

from agent_runtime import admin_containers as ac
from agent_runtime import code_execution as ce
from agent_runtime import turn_control

FAKE_DOCKER = '''#!{python}
import json, os, signal, subprocess, sys
from pathlib import Path

home, argv = Path({home!r}), sys.argv[1:]
with open(home / "asked", "a") as log:
    log.write(json.dumps(argv) + "\\n")
at_work = home / "at-work"
at_work.mkdir(exist_ok=True)
if argv[0] == "run":
    after = argv.index("--entrypoint")
    program, image, args = argv[after + 1], argv[after + 2], argv[after + 3:]
    if image == "absent:1":
        print("docker: Error response from daemon: No such image: absent:1", file=sys.stderr)
        sys.exit(125)
    mounts = {{m.split(":")[1]: m.split(":")[0] for flag, m in zip(argv, argv[1:]) if flag == "-v"}}
    works_in = argv[argv.index("--workdir") + 1] if "--workdir" in argv else ""
    where = mounts.get("/work") or mounts.get("/look") or (works_in if os.path.isdir(works_in) else None)
    label = next((v.split("=", 1)[1] for flag, v in zip(argv, argv[1:]) if flag == "--label"), "")
    child = subprocess.Popen([sys.executable if program in ("python", "/usr/bin/python3") else program, *args], cwd=where)
    entry = at_work / argv[argv.index("--name") + 1]
    entry.write_text(json.dumps([child.pid, label]))
    code = child.wait()
    entry.unlink(missing_ok=True)
    sys.exit(code if code >= 0 else 128 - code)
elif argv[0] == "ps":
    for entry in at_work.iterdir():
        print(entry.name, json.loads(entry.read_text())[1])
elif argv[0] == "kill":
    entry = at_work / argv[-1]
    os.kill(json.loads(entry.read_text())[0], signal.SIGKILL)
    entry.unlink(missing_ok=True)
'''


class Docker:
    def __init__(self, home: Path) -> None:
        self.home = home

    def asked(self, what="run"):
        log = self.home / "asked"
        return [a for a in map(json.loads, log.read_text().splitlines()) if a[0] == what] if log.is_file() else []


@pytest.fixture
def docker(tmp_path, monkeypatch):
    """Docker's stand-in, first on the PATH: a container is a process, and ends when it is killed by name."""
    home = tmp_path / "docker"
    home.mkdir()
    program = home / "docker"
    program.write_text(FAKE_DOCKER.format(python=sys.executable, home=str(home)))
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{home}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv(ce.WORK_ROOT_ENV, str(tmp_path / "root"))
    for name in (ce.SERVICE_ENV, ce.SERVICE_TOKEN_ENV, *ac.IMAGES.values(), ac.USER_ENV, "AGENT_ADMIN_TEST_MEMORY",
                 "AGENT_ADMIN_TEST_CPUS", "AGENT_ADMIN_TEST_PIDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT_ADMIN_TEST_IMAGE", "agent:1")
    monkeypatch.setattr(ac, "_SAID", {})
    return Docker(home)


@pytest.fixture
def service(docker, monkeypatch):
    """The code execution service on a port of its own, with this process as its client."""
    uvicorn = pytest.importorskip("uvicorn")
    import asyncio

    from gateway.code_exec import server

    monkeypatch.setenv(ce.SERVICE_TOKEN_ENV, "tok")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    srv = uvicorn.Server(uvicorn.Config(server.app, log_level="warning", lifespan="off"))
    threading.Thread(target=lambda: asyncio.run(srv.serve(sockets=[sock])), daemon=True).start()
    until = time.monotonic() + 10
    while not srv.started and time.monotonic() < until:
        time.sleep(0.01)
    url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    monkeypatch.setenv(ce.SERVICE_ENV, url)
    yield url
    srv.should_exit = True


@pytest.fixture(params=["here", "service"])
def where(request, docker):
    """Who starts the containers: this process, or the service it asks."""
    if request.param == "service":
        request.getfixturevalue("service")
    return request.param


def a_tree(name="run1/tree"):
    tree = ac.work_folder("admin_runs") / name
    tree.mkdir(parents=True)
    return tree


def is_over(pid_file: Path) -> bool:
    """Has it ended? One that nobody waited for yet has too."""
    pid = pid_file.read_text()
    try:
        os.kill(int(pid), 0)
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] == "Z"
    except ProcessLookupError:
        return True
    except OSError:                                # no /proc here
        return False


#: Says which process it is, then works for longer than any of these tests waits.
LONG = "import os, pathlib, time; pathlib.Path('pid').write_text(str(os.getpid())); time.sleep(120)"


def started(tree: Path) -> Path:
    until = time.monotonic() + 15
    while not (tree / "pid").is_file() or not (tree / "pid").read_text():
        assert time.monotonic() < until, "it did not start"
        time.sleep(0.05)
    return tree / "pid"


# --- what each is given ----------------------------------------------------------------------------

def test_none_has_a_network_a_capability_or_root(docker, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_ADMIN_FRONTEND_IMAGE", "front:1")
    monkeypatch.setenv("AGENT_VIEW_CHECK_IMAGE", "browser:1")
    monkeypatch.setenv("AGENT_QGIS_IMAGE", "qgis:1")
    monkeypatch.setenv("LUMEN_API_KEY", "sk-not-for-them")
    root, out, built = a_tree("try-1"), tmp_path / "out", tmp_path / "page"
    for folder in (out, built, root / "run", root / "tree"):
        folder.mkdir()
    made = {
        "grade": ac.argv("grade", "n", tree=root / "tree", args=["-m", "pytest", "x"]),
        "page": ac.argv("page", "n", tree=root / "tree", command="tsc --noEmit -p .", out=out),
        "browser": ac.argv("browser", "n", there=out, built=built, run=root / "run"),
        "try": ac.argv("try", "n", root=root),
        "qgis": ac.argv("qgis", "n", job=root / "tree", operation="process")}
    assert set(made) == set(ac.IMAGES) == set(ac.ASKED) == set(ac._KINDS)
    for kind, argv in made.items():
        said = " ".join(argv)
        for flag in ("docker run --rm --init --name n", "--network none", "--cap-drop ALL", "--security-opt no-new-privileges",
                     "--read-only", f"--user {ac._user(root)}", "--memory", "--pids-limit"):
            assert flag in said, (kind, flag)
        assert "--user 0" not in said
        assert "docker.sock" not in said and "sk-not" not in said and "--privileged" not in said
        assert argv[argv.index("--entrypoint") + 2] == os.getenv(ac.IMAGES[kind]), kind
        assert ("--cpu-shares 64" in said) is (kind in ("grade", "page")), "a grade gives way, someone at a page waits"
    mounts = {kind: [there for flag, there in zip(argv, argv[1:]) if flag == "-v"] for kind, argv in made.items()}
    assert mounts == {
        "grade": [f"{root}/tree:/work:rw"], "page": [f"{root}/tree:{ac.APP}:ro", f"{out}:/page:rw"],
        # The folder of the agent's socket and not the socket, which the changed agent could replace with a link.
        "browser": [f"{out}:/look:ro", f"{built}:/page:ro", f"{root}/run:/agent:ro"],
        "try": [f"{root}/tree:/work:ro", f"{root}/door:/door:ro", f"{root}/run:/try:rw", f"{root}/exec:{root}/exec:rw"],
        "qgis": [f"{root}/tree:{root}/tree:rw"]}
    assert made["grade"][-4:] == ["agent:1", "-m", "pytest", "x"]
    assert made["page"][-2:] == ["-c", f"PATH={ac.MODULES}/.bin:$PATH; tsc --noEmit -p ."]
    assert "TRY_AGENT_SOCKET" in made["try"][-1] and f"{root}/env" in made["try"]


def test_a_grade_has_an_identity_for_git_and_nothing_of_the_hosts(docker):
    argv = ac.argv("grade", "n", tree=a_tree(), args=["-m", "pytest"])
    env = [there for flag, there in zip(argv, argv[1:]) if flag == "--env"]
    assert "GIT_CONFIG_GLOBAL=/work/.git/gate.gitconfig" in env
    # Stage 269: an identity in the environment outranks a test's own `git -c user.name=…`.
    assert not [e for e in env if e.startswith(("GIT_AUTHOR_", "GIT_COMMITTER_")) or "KEY" in e]


def test_it_runs_as_the_folders_owner_and_never_as_root(docker, monkeypatch):
    """What one side writes is the other's to read (stages 170 and 342)."""
    tree = a_tree()

    class Owned:
        def __init__(self, uid, gid):
            self.st_uid, self.st_gid = uid, gid

        def stat(self):
            return self

    assert ac._user(tree) == f"{os.stat(tree).st_uid or 1000}:{os.stat(tree).st_gid or 1000}"
    assert ac._user(Owned(998, 997)) == "998:997"
    assert ac._user(Owned(0, 0)) == ac._user(None) == "1000:1000", "a folder of root's is read by somebody else"
    monkeypatch.setenv(ac.USER_ENV, "1234:5")
    assert ac._user(Owned(0, 0)) == "1234:5"
    monkeypatch.setenv(ac.USER_ENV, "0:0")
    with pytest.raises(ValueError, match="must not be root"):
        ac._user(Owned(0, 0))


# --- the same, whoever starts them -----------------------------------------------------------------

def test_what_it_prints_and_how_it_ended(where):
    tree = a_tree()
    says = "import sys; print('out é'); print('err', file=sys.stderr); open('left', 'w').write('x'); sys.exit(3)"
    assert ac.run("grade", 30, tree=tree, args=["-c", says]) == (3, "out é\n", "err\n")
    assert (tree / "left").read_text() == "x"


def test_a_stop_and_a_time_limit_end_the_container_itself(where):
    """The end of Docker's CLI does not end it."""
    stopped, late = a_tree("run1/stopped"), a_tree("run1/late")
    began = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        ac.run("grade", 2, tree=late, args=["-c", LONG])
    turn = turn_control.begin("admin-1")
    threading.Thread(target=lambda: (started(stopped), turn.event.set()), daemon=True).start()
    with turn_control.bound(turn), pytest.raises(turn_control.TurnCancelled):
        ac.run("grade", 100, tree=stopped, args=["-c", LONG])
    turn_control.end(turn)
    assert is_over(started(stopped)) and is_over(started(late)) and time.monotonic() - began < 30


def test_a_call_of_a_qgis_tool_is_one_of_them(where, docker, tmp_path, monkeypatch):
    """From the files it names to the file it makes, with a stand-in for the program that the worker runs (stage 370)."""
    from agent_runtime import file_store
    from rag_pipeline.qgis_headless_tools import qgis_processing_run_tool
    from rag_pipeline.tests.qgis_stand_in import program

    monkeypatch.setenv("AGENT_QGIS_IMAGE", "qgis:1")
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    program(docker.home)
    roads = file_store.create_output_file("roads.geojson", "the roads")["file_id"]
    said = json.loads(qgis_processing_run_tool("native:buffer", json.dumps({"INPUT": roads, "OUTPUT": "x.gpkg"})))
    assert said["ok"] is True, said
    assert json.loads(file_store.resolve_file_id(said["output_path"]).read_text())["inputs"]["INPUT"].endswith("/in/0/roads.geojson")
    assert len(docker.asked()) == 1 and not list(ac.work_folder("qgis_jobs").iterdir())


def test_only_the_containers_under_a_folder_are_ended(where):
    mine, another = a_tree("aaaaaaaaaaaa/grade/tree"), a_tree("aaaaaaaaaaaab/tree")
    with open(os.devnull, "wb") as nowhere:
        boxes = [ac.start("grade", nowhere, nowhere, tree=tree, args=["-c", LONG]) for tree in (mine, another)]
        started(mine), started(another)
        ac.end(mine.parent.parent)
        assert boxes[0].wait(20) != 0 and is_over(started(mine)) and not is_over(started(another))
        ac.end(another)
        assert boxes[1].wait(20) != 0


def test_one_that_docker_did_not_start_is_no_result(where, monkeypatch):
    """Before stage 353 a grade read "no such image" as a suite whose tests fail."""
    monkeypatch.setenv("AGENT_ADMIN_TEST_IMAGE", "absent:1")
    with pytest.raises(ac.NoContainer, match="No such image"):
        ac.run("grade", 30, tree=a_tree(), args=["-c", "1"])


# --- the service -----------------------------------------------------------------------------------

def ask(url, path="", method="POST", headers=None, **body):
    return requests.request(method, f"{url}{ac.ROUTE}{path}", json=body or None, timeout=10,
                            headers={"X-Iguide-Exec-Token": "tok", **(headers or {})})


def test_a_request_chooses_folders_and_nothing_of_dockers(service, docker):
    tree = a_tree()
    asked = {"kind": "grade", "tree": str(tree), "args": ["-c", "1"], "image": "theirs:1", "network": "host",
             "user": "0:0", "options": ["--privileged"], "volumes": ["/:/host"]}
    assert ask(service, **asked).status_code == 200
    until = time.monotonic() + 10
    while not docker.asked() and time.monotonic() < until:
        time.sleep(0.05)
    ran = ["docker", *docker.asked()[-1]]
    assert ran == ac.argv("grade", ran[ran.index("--name") + 1], tree=tree, args=["-c", "1"])


@pytest.mark.parametrize("body, says", [
    ({"kind": "shell", "tree": "{tree}"}, "kind is one of"),
    ({"kind": "grade", "args": []}, "tree"),
    ({"kind": "grade", "tree": "/etc", "args": []}, "not under the work root"),
    ({"kind": "grade", "tree": "{tree}/../../../../outside", "args": []}, "not under the work root"),
    ({"kind": "grade", "tree": "{root}/agentws_s1", "args": []}, "not a path"),
    ({"kind": "grade", "tree": "{tree}/link", "args": []}, "not under the work root"),
    ({"kind": "grade", "tree": "{tree}/nothing", "args": []}, "does not exist"),
    ({"kind": "browser", "there": "{tree}"}, "AGENT_VIEW_CHECK_IMAGE names no image"),
])
def test_what_the_service_refuses(service, docker, tmp_path, body, says):
    tree = a_tree()
    root = tmp_path / "root"
    (root / "agentws_s1").mkdir()
    (tmp_path / "outside").mkdir()
    (tree / "link").symlink_to(tmp_path / "outside")
    asked = {k: v.format(tree=tree, root=root) if isinstance(v, str) else v for k, v in body.items()}
    answer = ask(service, **asked)
    assert answer.status_code == 400 and says in answer.json()["error"], answer.text
    assert docker.asked() == []


def test_a_change_that_is_being_tried_starts_none_of_them(service, docker):
    """What a try asks for comes through a door that says which folder it is held to (stage 345)."""
    tree = a_tree("try-1/exec/admin_runs/x")
    held = {"X-Iguide-Exec-Root": "admin_runs/try-1/exec"}
    for path, method, body in (("", "POST", {"kind": "grade", "tree": str(tree), "args": []}),
                               ("/end", "POST", {"folder": str(tree)}), ("", "GET", {})):
        answer = ask(service, path, method, held, **body)
        assert answer.status_code == 400 and "being tried" in answer.json()["error"]
    assert requests.post(f"{service}{ac.ROUTE}", json={"kind": "grade"}, timeout=10).status_code == 401
    assert docker.asked() == []


def test_the_service_says_what_it_cannot_start(service, monkeypatch):
    assert ac.why_not("grade") == "" == ac.why_not("try")
    assert "AGENT_ADMIN_FRONTEND_IMAGE names no image" in ac.why_not("page")
    # One that was deployed before this stage does not know the question, and one that is away says nothing.
    monkeypatch.setattr(ac, "ROUTE", "/v1/never-heard-of-it")
    monkeypatch.setattr(ac, "_SAID", {})
    assert "its version is older than this agent's" in ac.why_not("grade")
    monkeypatch.setenv(ce.SERVICE_ENV, "http://127.0.0.1:9")
    assert ac.why_not("grade") == "", "it may be back when the grade needs it"


def test_a_service_from_before_there_was_a_kind_cannot_start_it(service, monkeypatch):
    """The two are deployed one after the other, and the tools that need the kind stay off until then."""
    monkeypatch.setattr(ac, "_SAID", {service: (time.monotonic(), dict.fromkeys(("grade", "page", "browser", "try"), ""))})
    assert "its version is older than this agent's" in ac.why_not("qgis") and ac.why_not("grade") == ""


def test_without_docker_none_can_be_started_here(docker, monkeypatch):
    monkeypatch.setenv("PATH", "/nowhere")
    assert ac.why_not("grade") == "Docker is not available where the agent runs."
    with pytest.raises(ac.NoContainer, match="could not be started"):
        ac.run("grade", 5, tree=a_tree(), args=["-c", "1"])


def test_a_service_that_is_away_for_a_moment_loses_nothing(service, monkeypatch):
    tree, asked = a_tree(), ce._ServiceClient.call
    failed = []

    def call(self, method, path, **kw):
        if len(failed) < 6 and (method == "GET" or not failed):
            failed.append(path)
            raise requests.ConnectionError("restarting")
        return asked(self, method, path, **kw)

    monkeypatch.setattr(ce._ServiceClient, "call", call)
    assert ac.run("grade", 30, tree=tree, args=["-c", "print(1)"]) == (0, "1\n", "") and len(failed) == 6


@pytest.mark.parametrize("answer, says", [
    (requests.ConnectionError("gone"), "does not answer"), (RuntimeError("code execution service: no run iguide-grade-1"), "no run")])
def test_a_container_that_was_lost_is_no_result(service, monkeypatch, answer, says):
    """The service was started again while it ran: the grade is not a failed one."""
    tree, asked = a_tree(), ce._ServiceClient.call

    def call(self, method, path, **kw):
        if method == "GET" and (tree / "pid").is_file():
            raise answer
        return asked(self, method, path, **kw)

    monkeypatch.setattr(ce._ServiceClient, "call", call)
    monkeypatch.setattr(ac, "SILENT_S", 0.5)
    with pytest.raises(ac.NoContainer, match=says):
        ac.run("grade", 60, tree=tree, args=["-c", LONG])
    assert is_over(started(tree)), "and what it left at work was ended"
