"""Trying an admin's change before anyone merges it (architecture stage 345, ``agent_runtime/admin_try.py``).

The changed agent here is a small Flask app in the repository the run was made from, and everything
around it is the real thing: the rebuild from the kept patch, the boot, the door and the relay. Under
test: what the changed code is given (no secret, by name or by value), what it can ask for and as
whom, what of the admin's request reaches it and what of its answer reaches the browser, that a try
is its admin's own, and that it ends and leaves nothing.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest
from flask import Flask

from agent_runtime import (admin_containers, admin_door, admin_frontend, admin_gate, admin_run, admin_try, fork_safe,
                           public_data_tools)
from api import admin_routes
from rag_pipeline.tests import test_admin_run as runs

pytestmark = pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="a try answers on a Unix socket")

AGENT = '''import os, pathlib
from flask import Flask, Response, jsonify, request
app = Flask(__name__)
SWITCHED = []

@app.route("/health")
def health():
    return "ok"

@app.route("/agent/seen", methods=["GET", "POST"])
def seen():
    r = jsonify(env=dict(os.environ), headers=dict(request.headers), body=request.get_data(as_text=True),
                query=request.query_string.decode(), cwd=os.getcwd(), switched=SWITCHED,
                rules=pathlib.Path(os.environ["AGENT_RULES_FILE"]).read_text() if "AGENT_RULES_FILE" in os.environ else "")
    r.set_cookie("jwt", "from-the-changed-code")
    r.headers["Location"] = "https://elsewhere.example"
    return r

@app.route("/agent/tool-installs/<name>", methods=["PUT"])
def switch(name):
    SWITCHED.append(name)
    return jsonify(ok=True)

@app.route("/agent/files/<fid>/download")
def download(fid):
    return Response("<script>1</script>", mimetype="text/html", headers={"Content-Disposition": "inline"})

@app.route("/agent/admin/changes")
def nested():
    return "the changed agent's own admin mode"
'''
SECRET = "sk-only-the-deployment-has-this"


@pytest.fixture
def source(tmp_path, monkeypatch):
    # A socket's path may be about 104 characters long, and pytest's folders are longer.
    short = Path(tempfile.mkdtemp(prefix="try", dir="/tmp"))
    # The grade is not what is tested here, so its test runs are left out.
    grade = admin_run.admin_gate.gate
    monkeypatch.setattr(admin_run.admin_gate, "gate", lambda *a, **k: {**grade(*a, **{**k, "run": False}), "ok": True})
    monkeypatch.setitem(runs.BASE, "api/__init__.py", "")
    monkeypatch.setitem(runs.BASE, "api/server.py", AGENT)
    yield runs.source.__wrapped__(tmp_path, monkeypatch), monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(short))
    for trial in admin_try._TRIES.values():
        trial.over.set()
    until(lambda: not any((short / "admin_runs").glob("try-*")))
    admin_try._TRIES.clear()
    shutil.rmtree(short, ignore_errors=True)


def until(done, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if done():
            return True
        time.sleep(0.05)
    return False


def a_run(files=runs.PLUGIN, owner="admin-1", state="graded"):
    job = admin_run.start("Add a doubler plugin\nwith a test", owner, engine=runs.engine_writing(files), dry_run=True,
                          background=False)
    assert job["state"] == state, job
    return job["id"]


def ready(job, owner="admin-1"):
    admin_try.start(job, owner)
    assert until(lambda: admin_try.view(job, owner)["state"] in ("ready", "failed"))
    seen = admin_try.view(job, owner)
    assert seen["state"] == "ready", seen
    return seen


def ask(job, path="agent/seen", owner="admin-1", method="GET", headers=None, query="", body=b""):
    answer = admin_try.relay(job, owner, method, path, query, headers or {}, body)
    return answer and (answer[0], dict(answer[1]), b"".join(answer[2]))


# --- the whole path ------------------------------------------------------------------------------

def test_a_change_runs_beside_the_deployed_agent_and_is_given_no_secret(source, monkeypatch, tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text('{"rules": []}')
    for name, value in {
        "OPENAI_API_KEY": SECRET, "AGENT_CHAT_API_KEY": SECRET, "AGENT_GATEWAY_TOKEN": SECRET,
        "OPENSEARCH_NODE": "https://search.example.org", "OPENSEARCH_USERNAME": "agent", "OPENSEARCH_PASSWORD": SECRET,
        "AGENT_NOTE": f"copied {SECRET} here", "AGENT_WHERE": "https://user:pw@db.example.org/x",
        "NEO4J_CONNECTION_STRING": "bolt://graph.example.org", "RS_EMBED_URL": "http://rs.example.org:8077/base",
        "AGENT_RULES_FILE": str(rules), "AGENT_RECURSION_LIMIT": "41", "JWT_ACCESS_TOKEN_SECRET": SECRET,
    }.items():
        monkeypatch.setenv(name, value)
    job = a_run()
    assert admin_try.view(job, "admin-1") == {
        "state": "none", "why_not": "", "missing": ["the knowledge graph"], "task": "Add a doubler plugin"}
    at = ready(job)
    assert at["current"] is True and at["round"] == 1

    status, headers, body = ask(job, method="POST", query="a=1&b=%20", body=b'{"q": 1}', headers={
        "Content-Type": "application/json", "Cookie": "jwt=the-admins", "Authorization": "Bearer the-admins",
        "X-API-KEY": "the-admins", "X-Iguide-Principal": "x", "Accept": "text/event-stream"})
    got = json.loads(body)
    assert status == 200 and got["body"] == '{"q": 1}' and got["query"] == "a=1&b=%20"
    assert not {"Cookie", "Authorization", "X-Api-Key", "X-Iguide-Principal"} & set(got["headers"]), \
        "the admin's sign-in is the deployment's, not the changed code's"
    assert got["headers"]["Accept"] == "text/event-stream"
    assert "Set-Cookie" not in headers and "Location" not in headers and "sandbox" in headers["Content-Security-Policy"]
    assert got["switched"] == ["doubler"], "a plugin the change adds is on for the admin who tries it"

    env = got["env"]
    assert SECRET not in json.dumps(env) and "pw@" not in json.dumps(env)
    assert not {"OPENAI_API_KEY", "OPENSEARCH_USERNAME", "AGENT_GATEWAY_TOKEN", "NEO4J_CONNECTION_STRING",
                "JWT_ACCESS_TOKEN_SECRET", "AGENT_ADMIN_SOURCE", "TRY_DOOR"} & set(env)
    assert env["AGENT_CHAT_API_KEY"] == "" and env["AGENT_MODE"] == "local" and env["AGENT_RECURSION_LIMIT"] == "41"
    door = env["AGENT_MODEL_PROXY_URL"].removesuffix("/model")
    assert door.startswith("http://127.0.0.1:"), "the boot gave the door's socket an address a client can dial"
    assert env["OPENSEARCH_NODE"] == f"{door}/search" and env["RS_EMBED_URL"] == f"{door}/to/RS_EMBED_URL/base"
    assert httpx.get(f"{door}/nothing", trust_env=False).status_code == 404, "and the door answers there"
    assert got["rules"] == '{"rules": []}', "the deployment's rules hold in a try too"
    root = Path(env["AGENT_FILE_STORAGE_ROOT"]).parents[1]
    assert got["cwd"] == str(root / "tree") and not (root / "tree" / ".git").exists()
    assert root.stat().st_mode & 0o077 == 0, "nobody else on this machine can reach it"

    assert admin_try.stop(job, "admin-1")["state"] == "stopped"
    assert until(lambda: not root.exists()), "a try leaves nothing"
    assert ask(job) is None


def test_in_a_deployment_the_changed_agent_is_a_container(source, monkeypatch):
    """Stage 353: started and ended through ``admin_containers``, whoever has Docker. Here it is a process
    that finds the container's folders where they are."""
    boxes, ended = [], []

    def start(kind, out, err, root):
        env = (root / "env").read_text()
        for inside, there in (("/work", "tree"), ("/try", "run"), ("/door", "door")):
            env = env.replace(f"={inside}", f"={root / there}")
        boot = Path(admin_try.__file__).with_name("admin_try_boot.py").read_text(encoding="utf-8")
        boxes.append((kind, fork_safe.popen([sys.executable, "-c", boot], cwd=str(root / "tree"), stdout=out, stderr=err,
                                            env=dict(line.split("=", 1) for line in env.splitlines()))))
        return boxes[-1][1]

    def end(folder):
        ended.append(folder)
        boxes[-1][1].kill()

    monkeypatch.setenv("AGENT_ADMIN_TEST_IMAGE", "agent:1")
    monkeypatch.setattr(admin_containers, "why_not", lambda kind: "")
    monkeypatch.setattr(admin_containers, "start", start)
    monkeypatch.setattr(admin_containers, "end", end)
    job = a_run()
    ready(job)
    root = admin_try._TRIES["admin-1"].root
    status, _, body = ask(job)
    assert status == 200 and json.loads(body)["cwd"] == str(root / "tree") and [kind for kind, _ in boxes] == ["try"]
    admin_try.stop(job, "admin-1")
    assert until(lambda: not root.exists()) and ended == [root] and boxes[0][1].poll() is not None


def test_a_try_is_its_admins_own_and_a_second_replaces_the_first(source, monkeypatch):
    first, second = a_run(), a_run()
    other = a_run(owner="admin-2")
    ready(first)
    root = admin_try._TRIES["admin-1"].root
    assert ask(first, owner="admin-2") is None and admin_try.view(first, "admin-2") is None
    assert admin_try.start(first, "admin-2") is None, "no such run of theirs"
    assert ask(second) is None, "a run that is not the one being tried"
    monkeypatch.setattr(admin_try, "MAX_TRIES", 1)
    with pytest.raises(admin_run.AdminRunConflict, match="by other admins"):
        admin_try.start(other, "admin-2")
    ready(second)
    assert ask(second) and ask(first) is None and until(lambda: not root.exists())


def test_only_the_agents_own_routes_are_passed_on(source):
    job = a_run()
    ready(job)
    assert ask(job, "agent/files/file_1/download")[2] == b"<script>1</script>"
    for path in ("health", "agent/admin/changes", "agent/../health", "agentic", "static/x"):
        assert ask(job, path) is None, path


# --- a change to the page itself (stage 349) ------------------------------------------------------

# Outside this run's scope, so it is graded as refused. A change that failed can be tried as well.
PAGE = {**runs.PLUGIN, "map-ui-prototype/src/App.tsx": "export default 1;\n"}


def test_a_changed_page_is_built_beside_the_agent_and_its_admin_section_has_this_run(source, monkeypatch, tmp_path):
    def build(app, work):
        assert (app / "src/App.tsx").is_file(), "the page of the changed tree"
        out = work / "page"
        (out / "examples").mkdir(parents=True)
        (out / "page.json").write_text('{"html": ""}')
        (out / "examples" / "one.json").write_text("{}")
        (out / "out.txt").symlink_to(app.parent / "api" / "server.py")
        return out

    monkeypatch.setattr(admin_frontend, "build_page", build)
    job = a_run(PAGE, state="rejected")
    admin_run.keep_picture(admin_run._load(job, "admin-1"), b"what the engine saw")
    seen = ready(job)
    assert seen["page"] == "built" and seen["page_log"] == ""
    assert admin_try.page_file(job, "admin-1", "page.json").read_text() == '{"html": ""}'
    assert admin_try.page_file(job, "admin-1", "examples/one.json")
    assert [admin_try.page_file(job, who, name) for who, name in (
        ("admin-2", "page.json"), ("admin-1", "none.json"), ("admin-1", "examples"), ("admin-1", "out.txt"),
        ("admin-1", "../tree/api/server.py"), ("admin-1", "/etc/hostname"))] == [None] * 6

    # Its Admin section reads the try's own admin mode, which has the run being tried and no other.
    assert ask(job, "agent/admin/changes")[2] == b"the changed agent's own admin mode"
    assert ask(job, "agent/admin/changes", method="POST") is None, "and starts nothing there"
    kept = admin_try._TRIES["admin-1"].root / "run" / "files" / "admin_runs"
    assert sorted(p.name for p in kept.iterdir()) == [f"{job}.{kind}" for kind in ("1.png", "events.jsonl", "json", "patch")]
    record = json.loads((kept / f"{job}.json").read_text())
    assert record["owner"] == "local-admin" and record["task"].startswith("Add a doubler") and "admin-1" not in str(record)

    admin_try.stop(job, "admin-1")
    assert admin_try.page_file(job, "admin-1", "page.json") is None


def test_a_page_that_does_not_build_says_so_and_the_agent_is_tried_without_it(source, monkeypatch):
    def fails(tree, work):
        raise RuntimeError("src/App.tsx (1:15): Expected an expression")

    monkeypatch.setattr(admin_frontend, "build_page", fails)
    job = a_run(PAGE, state="rejected")
    seen = ready(job)
    assert seen["page"] == "failed" and "Expected an expression" in seen["page_log"]
    assert ask(job) and admin_try.page_file(job, "admin-1", "page.json") is None
    assert ask(job, "agent/admin/changes") is None, "the deployed page is the one shown, and it has its own"

    built = []
    monkeypatch.setattr(admin_frontend, "build_page", lambda tree, work: built.append(tree))
    other = a_run({**runs.PLUGIN, "map-ui-prototype/README.md": "x\n", "map-ui-prototype/src/words.check.ts": "// a check\n"},
                  state="rejected")
    assert ready(other)["page"] == "" and not built, "a change that leaves the page as it is builds none"


def test_stop_ends_a_page_that_is_still_being_built(source, monkeypatch):
    began = []

    def slow(tree, work):
        began.append(work)
        admin_gate.run_watched(["sleep", "60"], 100)

    monkeypatch.setattr(admin_frontend, "build_page", slow)
    job = a_run(PAGE, state="rejected")
    admin_try.start(job, "admin-1")
    assert until(lambda: began) and admin_try.view(job, "admin-1")["page"] == "building"
    admin_try.stop(job, "admin-1")
    assert until(lambda: not began[0].exists(), 15), "the build ended with the try, and nothing is left of it"


def test_a_change_that_does_not_start_says_why(source):
    job = a_run()
    record = admin_run._load(job, "admin-1")
    admin_run._patch_path(job).write_text(admin_run._patch_path(job).read_text().replace(
        "+def double(x):", "+def double(x):  # not what was graded"))
    admin_try.start(job, "admin-1")
    assert until(lambda: admin_try.view(job, "admin-1")["state"] == "failed")
    assert "is not the one the gate graded" in admin_try.view(job, "admin-1")["error"], "only the graded change is run"

    broken = {"api/server.py": "raise RuntimeError('a slip in the change')\n"}
    trial = admin_try.Try(job=job, owner="admin-1", round=1, tree=record.tree)
    admin_try._TRIES["admin-1"] = trial
    admin_try._run(trial, lambda dest: runs.write(dest, {"api/__init__.py": "", **broken}) or [])
    seen = admin_try.view(job, "admin-1")
    assert seen["state"] == "failed" and seen["error"] == "the changed agent did not start"
    assert "a slip in the change" in seen["log"]


def test_a_try_nobody_uses_ends(source, monkeypatch):
    job = a_run()
    ready(job)
    monkeypatch.setattr(admin_try, "IDLE_S", -1)
    assert until(lambda: admin_try.view(job, "admin-1")["state"] == "stopped")
    assert "nobody was using it" in admin_try.view(job, "admin-1")["error"]


def test_the_agent_ends_when_its_door_is_gone(source):
    """What ends a container whose starter was killed: nothing else would."""
    boot = Path(admin_try.__file__).with_name("admin_try_boot.py").read_text()
    code = boot.replace('if __name__ == "__main__":\n    main()', "watch('/tmp/no-door-here', 60, pause=0.01)")
    import subprocess

    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0 and "nobody answers at its door" in done.stdout


# --- when it cannot be tried ---------------------------------------------------------------------

def test_why_a_change_cannot_be_tried(source, monkeypatch):
    job = a_run()
    record = admin_run.get(job, "admin-1")
    assert "still being made" in admin_try.why_not({**record, "state": "working"})
    assert admin_try.why_not({**record, "state": "grading"}) == "", "it can be used while it is being graded"
    assert "no change" in admin_try.why_not({**record, "id": "000000000000"})
    monkeypatch.setenv("AGENT_MODE", "dev")
    assert "AGENT_ADMIN_TEST_IMAGE is not set" in admin_try.why_not(record)
    monkeypatch.setenv("AGENT_ADMIN_TEST_IMAGE", "agent:1")
    monkeypatch.setattr(admin_try.shutil, "which", lambda name: None)
    assert "Docker" in admin_try.why_not(record)
    monkeypatch.setenv("AGENT_CODE_EXEC_SERVICE_URL", "http://code-exec:5057")
    monkeypatch.setattr(admin_containers, "why_not", lambda kind: f"the code execution service cannot start a {kind}")
    assert admin_try.why_not(record) == "the code execution service cannot start a try"
    with pytest.raises(admin_run.AdminRunConflict):
        admin_try.start(job, "admin-1")


def test_a_container_gets_its_settings_only(monkeypatch):
    monkeypatch.setenv("AGENT_CODE_EXEC_BACKEND", "docker")
    monkeypatch.setenv("LUMEN_API_KEY", SECRET)
    monkeypatch.setenv("SOMEBODYS_VARIABLE", "of this host")
    env = admin_try.environment({"tree": "/work", "run": "/try", "door": "/door", "exec": "/w/exec"}, True)
    assert "SOMEBODYS_VARIABLE" not in env and "PATH" not in env and SECRET not in json.dumps(env)
    assert env["AGENT_CODE_EXEC_BACKEND"] == "docker" and env["AGENT_CODE_EXEC_SERVICE_URL"] == "{door}/exec"
    assert env["HTTPS_PROXY"] == env["https_proxy"] == "{net}" and env["PYTHONPATH"] == "/work"


def test_a_change_to_the_profile_is_tried_as_the_change_has_it(monkeypatch):
    """What the deployment's profile put into the environment would hold over, or stop, the changed one."""
    monkeypatch.setenv("AGENT_PROFILE", '{"access": {"create": "admin"}, "settings": {"AGENT_MAX_TURNS": 8}}')
    monkeypatch.setenv("AGENT_CREATE_ROLE", "2")
    monkeypatch.setenv("AGENT_MAX_TURNS", "8")
    monkeypatch.setenv("AGENT_MAX_TURNS_PER_USER", "3")
    env = admin_try.environment({"tree": "/work", "run": "/try", "door": "/door", "exec": "/w/exec"}, False)
    assert "AGENT_CREATE_ROLE" not in env and "AGENT_MAX_TURNS" not in env
    assert "GDAL_SKIP" in os.environ and "GDAL_SKIP" not in env, "the changed code says what it may open"
    assert env["AGENT_MAX_TURNS_PER_USER"] == "3" and env["AGENT_PROFILE"].startswith("{")


# --- the door --------------------------------------------------------------------------------------

@pytest.fixture
def door(monkeypatch):
    """A door, with each of the gateway's apps replaced by one that says what it was asked."""
    from starlette.requests import Request
    from starlette.responses import JSONResponse

    async def echo(scope, receive, send):
        r = Request(scope, receive)
        await JSONResponse({"path": r.url.path, "headers": dict(r.headers), "body": (await r.body()).decode(),
                            "query": r.url.query})(scope, receive, send)

    for service in {s.app for s in admin_door._SERVICES.values()}:
        monkeypatch.setattr(f"{service}.app", echo)
    for name in ("AGENT_MODEL_PROXY_URL", "AGENT_CODE_EXEC_SERVICE_URL", "AGENT_WEB_SERVICE_URL", *admin_door.RELAYED):
        monkeypatch.delenv(name, raising=False)
    folder = Path(tempfile.mkdtemp(prefix="door", dir="/tmp"))
    opened = admin_door.Door(folder, "http://cilogon.org/users/7", "admin_runs/try-1/exec")
    yield opened
    opened.close()
    shutil.rmtree(folder, ignore_errors=True)


def through(door, method, path, **kw):
    with httpx.Client(transport=httpx.HTTPTransport(uds=str(door.http)), base_url="http://door", trust_env=False) as c:
        return c.request(method, path, **kw)


def test_the_door_says_who_is_asking_and_takes_no_ones_word_for_it(door, monkeypatch):
    monkeypatch.setenv("AGENT_CODE_EXEC_SERVICE_TOKEN", "exec-token")
    got = through(door, "POST", "/model/lumen/v1/chat/completions?x=1", content=b"{}", headers={
        "X-Iguide-User": "somebody-else", "X-Iguide-Turn": "turn-1", "X-Iguide-Proxy-Token": "guess",
        "X-Iguide-Principal": "admin"}).json()
    assert got["path"] == "/lumen/v1/chat/completions" and got["query"] == "x=1" and got["body"] == "{}"
    own = {k: v for k, v in got["headers"].items() if k.startswith("x-iguide-")}
    assert own == {"x-iguide-user": "http://cilogon.org/users/7", "x-iguide-turn": "turn-1",
                   "x-iguide-exec-root": "admin_runs/try-1/exec"}
    run = through(door, "POST", "/exec/v1/runs", headers={"x-iguide-exec-root": "", "x-iguide-exec-token": "guess"}).json()
    assert run["path"] == "/v1/runs" and run["headers"]["x-iguide-exec-root"] == "admin_runs/try-1/exec"
    assert run["headers"]["x-iguide-exec-token"] == "exec-token"
    for path in ("/", "/nothing", "/to/HOME/x", "/to/RS_EMBED_URL/health"):
        assert through(door, "GET", path).status_code == 404, path


def test_the_door_passes_on_to_the_services_the_deployment_runs(door, monkeypatch):
    """``/model`` to the deployment's proxy with its token, and ``/to/<NAME>`` to where that variable points."""
    asked = []

    async def relay(base, scope, receive, send):
        from starlette.responses import JSONResponse

        asked.append((base, scope["path"], dict(scope["headers"]).get(b"x-iguide-proxy-token")))
        await JSONResponse({})(scope, receive, send)

    monkeypatch.setattr(admin_door, "_relay", relay)
    monkeypatch.setenv("AGENT_MODEL_PROXY_URL", "http://model-proxy:5056/")
    monkeypatch.setenv("AGENT_MODEL_PROXY_TOKEN", "proxy-token")
    monkeypatch.setenv("MCP_SERVER_URL", "http://mcp-server:8000/mcp/")
    through(door, "GET", "/model/v1/providers")
    through(door, "POST", "/to/MCP_SERVER_URL/mcp/")
    assert asked == [("http://model-proxy:5056", "/v1/providers", b"proxy-token"), ("http://mcp-server:8000", "/mcp/", None)]


def connect(door, request):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(10)
        s.connect(str(door.net))
        s.sendall(request)
        got = s.recv(4096)
        if b" 200 " in got.split(b"\r\n")[0]:
            s.sendall(b"hello")
            got += s.recv(4096)
        return got


def test_the_second_door_reaches_public_addresses_over_https_and_no_others(door, monkeypatch):
    names = {"data.example.org": "93.184.216.34", "inside.example.org": "10.0.0.5"}
    look_up = public_data_tools.resolve_public
    monkeypatch.setattr(public_data_tools, "resolve_public", lambda host: look_up(host, lambda name, *a, **k: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", (names.get(name, name), 443))]))
    dialled = []

    async def echo(address, port):
        """The far side: says back what it is sent."""
        dialled.append((address, port))
        here, there = socket.socketpair()

        async def far():
            r, w = await asyncio.open_unix_connection(sock=there)
            w.write((await r.read(100)).upper())
            await w.drain()
            w.close()

        asyncio.ensure_future(far())
        return await asyncio.open_unix_connection(sock=here)

    monkeypatch.setattr(admin_door.asyncio, "open_connection", echo)
    ok = connect(door, b"CONNECT data.example.org:443 HTTP/1.1\r\nHost: data.example.org\r\n\r\n")
    assert ok.startswith(b"HTTP/1.1 200") and ok.endswith(b"HELLO")
    assert dialled == [("93.184.216.34", 443)], "it dials the address it checked"
    for target in ("inside.example.org:443", "127.0.0.1:443", "169.254.169.254:443", "data.example.org:80"):
        assert connect(door, f"CONNECT {target} HTTP/1.1\r\n\r\n".encode()).startswith(b"HTTP/1.1 403"), target
    assert connect(door, b"GET http://data.example.org/ HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403")
    assert len(dialled) == 1


# --- the routes -----------------------------------------------------------------------------------

@pytest.fixture
def page(source):
    who = {"owner": "admin-1"}
    app = Flask(__name__)
    refuse = lambda: (None, (json.dumps({"error": "admins only"}), 403))      # noqa: E731
    app.register_blueprint(admin_routes.make_blueprint(lambda: (who["owner"], None) if who["owner"] else refuse()))
    return app.test_client(), who


def test_the_routes_give_a_changed_page_as_a_file_that_runs_nothing(page, monkeypatch):
    def build(tree, work):
        (work / "page").mkdir()
        (work / "page" / "page.json").write_text("{}")
        (work / "page" / "own.html").write_text("<script>1</script>")

    monkeypatch.setattr(admin_frontend, "build_page", build)
    client, who = page
    job = a_run(PAGE, state="rejected")
    at = f"/agent/admin/changes/{job}/try"
    assert client.get(f"{at}/page/page.json").status_code == 404, "nothing is running yet"
    client.post(at)
    assert until(lambda: client.get(at).json["state"] == "ready")
    got = client.get(f"{at}/page/own.html")
    assert got.status_code == 200 and got.headers["Content-Security-Policy"] == "sandbox allow-downloads"
    assert got.headers["X-Content-Type-Options"] == "nosniff" and "no-cache" in got.headers["Cache-Control"]
    assert client.get(f"{at}/page/page.json").json == {} and client.get(f"{at}/page/none.js").status_code == 404
    who["owner"] = "admin-2"
    assert client.get(f"{at}/page/page.json").status_code == 404
    who["owner"] = None
    assert client.get(f"{at}/page/page.json").status_code == 403, "the browser's pass is for the agent's files alone"


def test_the_routes_start_use_and_end_a_try(page):
    client, who = page
    job = a_run()
    at = f"/agent/admin/changes/{job}/try"
    assert client.get(at).json["state"] == "none"
    assert client.get(f"{at}/agent/seen").status_code == 409, "nothing is running yet"
    started = client.post(at)
    assert started.status_code == 202 and "iguide_try=" in started.headers["Set-Cookie"]
    assert "HttpOnly" in started.headers["Set-Cookie"] and f"Path={at}/" in started.headers["Set-Cookie"]
    assert until(lambda: client.get(at).json["state"] == "ready")
    assert client.get(f"{at}/agent/seen?x=1").json["query"] == "x=1"

    who["owner"] = None
    page_link = client.get(f"{at}/agent/files/file_1/download")
    assert page_link.status_code == 200, "an image or a link carries no key, only the pass the browser was given"
    assert "sandbox" in page_link.headers["Content-Security-Policy"], "and what the change wrote runs no script here"
    assert client.get(f"{at}/agent/seen").status_code == 403, "the pass is for files alone"
    assert client.post(f"{at}/agent/files/file_1/download").status_code == 403
    assert client.get(at).status_code == 403
    client.delete_cookie("iguide_try", path=f"{at}/")
    assert client.get(f"{at}/agent/files/file_1/download").status_code == 403

    who["owner"] = "admin-2"
    assert client.get(at).status_code == client.post(at).status_code == 404
    who["owner"] = "admin-1"
    idle = admin_run.start("Add nothing", "admin-1", engine=lambda work, prompt: {"ok": True}, dry_run=True, background=False)
    nothing = client.post(f"/agent/admin/changes/{idle['id']}/try")
    assert nothing.status_code == 409 and "change" in nothing.json["error"], "a run with nothing to try says so"
    who["owner"] = "admin-1"
    assert client.delete(at).json["state"] == "stopped"
    assert client.get(f"{at}/agent/seen").status_code == 409
