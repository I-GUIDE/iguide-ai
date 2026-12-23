"""An agent per signed-in user, started and reclaimed by the gateway (architecture stage 277).

Under test:
- the pool: one agent per user, a warm agent claimed before any start, one start for concurrent
  first requests, idle reclaim that spares a turn in flight, the cap, and start failures;
- the docker launcher: the argv it builds, with no value of a passed variable in it;
- the front: each signed-in user's turn and forwarded routes go to their own agent, a caller it
  cannot name goes to the shared one, a turn is released when its stream ends, and the boot refuses
  a pool it could not route.

No container is started: the launcher's ``run`` and the pool's launcher are fakes, and the agents
the front talks to are local Flask apps.
"""
from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import pytest

jwt = pytest.importorskip("jwt")
pytest.importorskip("flask")

from flask import Flask, Response, jsonify, request  # noqa: E402

from api import internal_routes  # noqa: E402
from gateway import agent_pool as AP  # noqa: E402
from rag_pipeline.tests.test_gateway_front import COOKIE, GW_TOKEN, SECRET, _serve, token  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeLauncher:
    def __init__(self, urls=None, fail=False):
        self.started, self.stopped = [], []
        self.urls = urls
        self.fail = fail
        self.lock = threading.Lock()

    def start(self, name):
        with self.lock:
            self.started.append(name)
            n = len(self.started)
        if self.fail:
            raise AP.StartFailed("docker run failed (runtime runsc): unknown runtime")
        time.sleep(0.05)
        return self.urls[(n - 1) % len(self.urls)] if self.urls else f"http://{name}:5002"

    def stop(self, name):
        self.stopped.append(name)


def _pool(launcher=None, **kw):
    kw.setdefault("warm", 0)
    kw.setdefault("healthy", lambda url: True)
    kw.setdefault("refill_async", False)
    kw.setdefault("sleep", lambda s: None)
    return AP.Pool(launcher or FakeLauncher(), **kw)


def test_off_by_default(monkeypatch):
    monkeypatch.delenv(AP.ENV, raising=False)
    assert AP.enabled() is False


def test_one_agent_per_user_and_the_same_one_each_time():
    p = _pool()
    a1, a2, b = p.url_for("alice"), p.url_for("alice"), p.url_for("bob")
    assert a1 == a2 and a1 != b and len(p.launcher.started) == 2
    assert all("alice" not in n and "bob" not in n for n in p.launcher.started)
    assert all(n.startswith(AP.NAME_PREFIX) for n in p.launcher.started)


def test_a_warm_agent_is_claimed_without_a_start_and_is_replaced():
    p = _pool(warm=1)
    p.fill()
    assert len(p.launcher.started) == 1 and p.stats()["warm"] == 1
    url = p.url_for("alice")
    assert url.endswith(p.launcher.started[0] + ":5002")
    assert len(p.launcher.started) == 2 and p.stats() == {"agents": 2, "assigned": 1, "warm": 1,
                                                          "warm_ready": 1, "busy": 0, "max": AP.DEFAULT_MAX}


def test_concurrent_first_requests_start_one_agent():
    p = _pool()
    urls = []
    threads = [threading.Thread(target=lambda: urls.append(p.url_for("alice"))) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(urls)) == 1 and len(p.launcher.started) == 1


def test_idle_agents_are_reclaimed_and_a_turn_in_flight_is_spared():
    clock = Clock()
    p = _pool(idle_s=900, clock=clock)
    p.url_for("idle-user")
    with p.lease("busy-user"):
        clock.t += 901
        assert len(p.sweep()) == 1
        assert p.stats()["assigned"] == 1 and p.stats()["busy"] == 1
    clock.t += 901
    assert len(p.sweep()) == 1 and p.stats()["agents"] == 0
    assert len(p.launcher.stopped) == 2


def test_at_the_cap_the_least_recent_idle_agent_goes_and_all_busy_is_refused():
    clock = Clock()
    p = _pool(max_agents=2, clock=clock)
    p.url_for("a")
    clock.t += 1
    p.url_for("b")
    clock.t += 1
    p.url_for("c")                                   # a was the least recent
    assert len(p.launcher.stopped) == 1 and p.stats()["agents"] == 2
    with p.lease("b"), p.lease("c"):
        with pytest.raises(AP.PoolFull):
            p.url_for("d")


def test_a_booting_warm_agent_is_claimed_before_anyone_is_evicted(caplog):
    """Stage 279, seen live: at the cap, a warm agent still booting was passed over and an idle
    user's agent was stopped to make room for a third start."""
    gate = threading.Event()

    class Slow(FakeLauncher):
        def start(self, name):
            url = super().start(name)
            if len(self.started) == 2:
                gate.wait(5)
            return url

    p = _pool(Slow(), max_agents=2, warm=1)
    a_url = p.url_for("a")
    filler = threading.Thread(target=p.fill)
    filler.start()
    deadline = time.monotonic() + 5
    while len(p.launcher.started) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    got = []
    b = threading.Thread(target=lambda: got.append(p.url_for("b")))
    b.start()
    time.sleep(0.2)
    assert p.launcher.stopped == [], "nobody is evicted while a warm agent boots"
    gate.set()
    b.join(5)
    filler.join(5)
    assert got == [f"http://{p.launcher.started[1]}:5002"] and len(p.launcher.started) == 2
    assert p.url_for("a") == a_url and p.stats()["assigned"] == 2


def test_starts_evictions_and_reclaims_are_logged_without_the_user(caplog):
    clock = Clock()
    p = _pool(max_agents=1, clock=clock)
    with caplog.at_level("INFO", logger="gateway.agent_pool"):
        p.url_for("alice@example.org")
        clock.t += 1
        p.url_for("bob@example.org")
        clock.t += 10_000
        p.sweep()
    text = caplog.text
    assert "started" in text and "at its cap of 1" in text and "idle" in text
    assert "alice" not in text and "bob" not in text


def test_a_failed_start_is_reported_and_forgotten():
    p = _pool(FakeLauncher(fail=True))
    with pytest.raises(AP.StartFailed, match="unknown runtime"):
        p.url_for("alice")
    assert p.stats()["agents"] == 0 and p.launcher.stopped == p.launcher.started


def test_an_agent_that_never_answers_health_is_given_up():
    clock = Clock()

    def sleep(s):
        clock.t += s

    p = _pool(healthy=lambda url: False, start_timeout_s=5, clock=clock, sleep=sleep)
    with pytest.raises(AP.StartFailed, match="within 5 s"):
        p.url_for("alice")
    assert p.stats()["agents"] == 0 and len(p.launcher.stopped) == 1


def test_the_launcher_passes_variables_by_name_and_defaults_to_gvisor(monkeypatch):
    runs = []

    def run(argv, **kw):
        runs.append(SimpleNamespace(argv=argv, env=kw.get("env") or {}))
        return SimpleNamespace(returncode=0, stderr="", stdout="id")

    monkeypatch.setenv("AGENT_MODEL_PROXY_TOKEN", "proxy-secret")
    monkeypatch.setenv("UNLISTED_SECRET", "nope")
    launcher = AP.DockerLauncher(image="iguide-agent:x", network="iguide-agents",
                                 env_names=["AGENT_MODEL_PROXY_TOKEN"], mounts=["files:/data/files"], run=run)
    assert launcher.start("iguide-agent-u-abc") == "http://iguide-agent-u-abc:5002"
    argv = runs[0].argv
    assert argv[argv.index("--runtime") + 1] == "runsc"
    assert argv[argv.index("--network") + 1] == "iguide-agents" and argv[-1] == "iguide-agent:x"
    assert "-e" in argv and "AGENT_MODEL_PROXY_TOKEN" in argv and "files:/data/files" in argv
    assert not any("proxy-secret" in a for a in argv), "a value never goes into the argv"
    assert runs[0].env["AGENT_MODEL_PROXY_TOKEN"] == "proxy-secret"
    assert "UNLISTED_SECRET" not in runs[0].env
    assert {"--cap-drop", "ALL", "no-new-privileges"} <= set(argv)


def test_every_agent_is_told_what_the_deployment_does_not_allow(monkeypatch):
    """Stages 365 and 379. Without the profile an agent would have every plugin, and everyone every right. Without
    the mode it would be one for developers, and without the other two it would not know what is switched off, or
    asked about first."""
    rules = {"AGENT_PROFILE": "production", "AGENT_MODE": "token", "AGENT_PLUGINS_DISABLED": "auto_approve",
             "AGENT_RULES_FILE": "/etc/iguide/rules.json"}
    for name, value in {**rules, "AGENT_POOL_IMAGE": "iguide-agent:x", "AGENT_POOL_NETWORK": "iguide-agents",
                        "OPENAI_BASE_URL": "http://model-proxy:5056"}.items():
        monkeypatch.setenv(name, value)
    for listed in ("OPENAI_BASE_URL, AGENT_PROFILE", ""):
        monkeypatch.setenv("AGENT_POOL_ENV", listed)
        ran = []
        launcher = AP.DockerLauncher.from_env()
        launcher._run = lambda argv, **kw: ran.append((argv, kw["env"])) or SimpleNamespace(returncode=0)
        launcher.start("iguide-agent-u-abc")
        (argv, env), = ran
        given = [argv[i + 1] for i, word in enumerate(argv) if word == "-e"]
        assert set(rules) <= set(given) and len(given) == len(set(given))
        assert {name: env[name] for name in rules} == rules
        assert ("OPENAI_BASE_URL" in env) is bool(listed), "anything else is passed only where it is listed"


def test_a_failed_docker_run_names_the_runtime():
    def run(argv, **kw):
        return SimpleNamespace(returncode=125, stderr="docker: Error response from daemon: unknown or "
                                                       "invalid runtime name: runsc\n", stdout="")

    launcher = AP.DockerLauncher(image="i", network="n", run=run)
    with pytest.raises(AP.StartFailed) as err:
        launcher.start("x")
    assert "runtime runsc" in str(err.value) and "invalid runtime name" in str(err.value)
    with pytest.raises(ValueError):
        AP.DockerLauncher(image="", network="n")


# --- the front ------------------------------------------------------------------------------------

class NamedAgent:
    """An agent that says which one it is in its answer."""

    def __init__(self, label):
        self.label, self.calls = label, []
        self.app = Flask(f"agent-{label}")

        @self.app.route("/internal/agent/chat/stream", methods=["POST"])
        def internal():
            self.calls.append(request.headers.get(internal_routes.PRINCIPAL_HEADER))

            def gen():
                yield 'event: turn\ndata: {"turn_id": "0123456789abcdef0123456789abcdef"}\n\n'
                yield f'event: answer\ndata: {{"answer": "{self.label}"}}\n\n'
            return Response(gen(), mimetype="text/event-stream")

        @self.app.route("/agent/admin/changes", methods=["GET"])
        @self.app.route("/agent/plugins", methods=["GET"])
        def plugins():
            return jsonify({"agent": self.label})


@pytest.fixture
def front(monkeypatch, tmp_path):
    from gateway.front import server as front_server

    monkeypatch.setenv("JWT_ACCESS_TOKEN_SECRET", SECRET)
    monkeypatch.setenv("JWT_ACCESS_TOKEN_NAME", COOKIE)
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    for name in ("AGENT_MIN_ROLE", "AGENT_TOKEN_STRICT", "DEMO_MODE", "AGENT_CHAT_API_KEY",
                 "AGENT_CHAT_ONLY_KEYS", "AGENT_CHAT_ONLY_SOURCES", "AGENT_DAILY_CREDIT_LIMIT",
                 "AGENT_GATEWAY_STORAGE", "AGENT_GATEWAY_CHECKS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.setenv(internal_routes.TOKEN_ENV, GW_TOKEN)
    monkeypatch.setenv("AGENT_GATEWAY_SIGNIN", "1")
    monkeypatch.setenv(AP.ENV, "1")
    shared, first, second = NamedAgent("shared"), NamedAgent("first"), NamedAgent("second")
    monkeypatch.setenv("AGENT_GATEWAY_AGENT_URL", _serve(shared.app))
    p = _pool(FakeLauncher(urls=[_serve(first.app), _serve(second.app)]))
    AP.set_pool(p)
    yield front_server.app.test_client(), p
    AP.set_pool(None)


def _turn(client, cookie=None):
    client.delete_cookie(COOKIE)
    if cookie:
        client.set_cookie(COOKIE, cookie)
    r = client.post("/agent/chat/stream", json={"userQuery": "hi"})
    return r.get_data(as_text=True)


def test_each_user_s_turn_goes_to_their_own_agent(front):
    client, p = front
    alice = token(id="http://cilogon.org/serverE/users/1")
    bob = token(id="http://cilogon.org/serverE/users/2")
    assert '"answer": "first"' in _turn(client, alice)
    assert '"answer": "second"' in _turn(client, bob)
    assert '"answer": "first"' in _turn(client, alice)
    assert len(p.launcher.started) == 2 and p.stats()["busy"] == 0, "released when the stream ends"


def test_a_caller_the_front_cannot_name_goes_to_the_shared_agent(front, monkeypatch):
    client, p = front
    monkeypatch.setenv("AGENT_MODE", "dev")              # dev mode, no cookie: nobody
    assert '"answer": "shared"' in _turn(client)
    assert p.launcher.started == []


def test_an_admins_runs_are_the_shared_agents(front):
    """Stage 353: a run goes on when its page is closed, and a user's own agent is reclaimed when idle."""
    client, p = front
    client.set_cookie(COOKIE, token(id="http://cilogon.org/serverE/users/1"))
    assert client.get("/agent/admin/changes").get_json() == {"agent": "shared"} and p.launcher.started == []
    assert client.get("/agent/plugins").get_json() == {"agent": "first"}


def test_forwarded_routes_follow_the_user(front):
    client, p = front
    client.set_cookie(COOKIE, token(id="http://cilogon.org/serverE/users/1"))
    assert client.get("/agent/plugins").get_json() == {"agent": "first"}
    assert client.get("/health").get_json()["agent_pool"]["assigned"] == 1


def test_every_agent_busy_is_a_503_with_a_message(front):
    client, _ = front

    class Full:
        def lease(self, user):
            raise AP.PoolFull("every agent is busy")

    AP.set_pool(Full())
    client.set_cookie(COOKIE, token())
    r = client.post("/agent/chat/stream", json={"userQuery": "hi"})
    assert r.status_code == 503 and "busy" in r.get_json()["error"]


def test_the_boot_refuses_a_pool_it_could_not_route(monkeypatch):
    from gateway.front import server as front_server

    monkeypatch.setenv(AP.ENV, "1")
    monkeypatch.delenv("AGENT_GATEWAY_SIGNIN", raising=False)
    with pytest.raises(SystemExit, match="AGENT_GATEWAY_SIGNIN"):
        front_server.check_agent_pool()
    monkeypatch.setenv("AGENT_GATEWAY_SIGNIN", "1")
    monkeypatch.delenv("AGENT_POOL_IMAGE", raising=False)
    with pytest.raises(SystemExit, match="AGENT_POOL_IMAGE"):
        front_server.check_agent_pool()
    monkeypatch.setenv("AGENT_POOL_IMAGE", "img")
    monkeypatch.setenv("AGENT_POOL_NETWORK", "net")
    front_server.check_agent_pool()


def test_a_booting_warm_agent_is_warm_but_not_ready():
    """Stage 287: /health counted a warm agent still booting as warm, and the probe's wait trusted it."""
    gate = threading.Event()
    p = _pool(warm=1, healthy=lambda url: gate.is_set(), sleep=lambda s: time.sleep(0.01))
    t = threading.Thread(target=p.fill)
    t.start()
    try:
        deadline = time.time() + 5
        while p.stats()["agents"] == 0 and time.time() < deadline:
            time.sleep(0.01)
        assert p.stats()["warm"] == 1 and p.stats()["warm_ready"] == 0
    finally:
        gate.set()
        t.join(5)
    assert p.stats()["warm"] == 1 and p.stats()["warm_ready"] == 1
