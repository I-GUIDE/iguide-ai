"""A user's JupyterHub behind the gateway (stage 362).

The platform's sign-in stops at the front. The front makes a user's hub token, and the agent asks it for one with
the ticket that came with the user's request. Three servers run here, as in a deployment: the front, the agent, and
a hub that signs users in with the platform's token.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import jwt
import pytest
import requests
import yaml
from cryptography.fernet import Fernet
from flask import Flask, jsonify, make_response, request

from agent_runtime import identity
from agent_runtime.plugins.packages import platform_jupyter as pj
from agent_runtime.plugins.packages.platform_jupyter import hub_auth, hub_kernel
from agent_runtime.plugins.packages.platform_jupyter.hub import HubError
from api import internal_routes
from api import server as agent_api
from gateway import hub_tokens
from gateway.front import server as front_server

from .test_gateway_secrets import COOKIE, GW_TOKEN, SECRET, USER, _serve, env, token  # noqa: F401 - the fixture

OTHER = "http://cilogon.org/serverE/users/8"


def signed_in(user=USER, **claims):
    return jwt.encode({"id": user, "role": 4, "exp": 9e9, **claims}, SECRET, algorithm="HS256")


@pytest.fixture
def hub(env):  # noqa: F811
    """The platform's hub: ``/hub/login`` reads the platform's token from its cookie."""
    app = Flask("hub")
    app.made, app.open = [], True

    def who():
        return request.cookies.get("jupyterhub-session-id")

    @app.route("/hub/login")
    def login():
        try:
            user = jwt.decode(request.cookies.get(COOKIE, ""), SECRET, algorithms=["HS256"])["id"]
        except jwt.InvalidTokenError:
            user = None
        if user is None or not app.open:
            return "", 302, {"Location": "https://platform.example/login"}
        answer = make_response("", 302)
        answer.set_cookie("jupyterhub-session-id", "iguide-user-" + user.rsplit("/", 1)[1])
        answer.set_cookie("_xsrf", "x")
        return answer

    @app.route("/hub/api/user")
    def me():
        return jsonify({"name": who()})

    @app.route("/hub/api/users/<name>/tokens", methods=["POST"])
    def make(name):
        assert name == who()
        app.made.append((name, request.get_json()))
        return jsonify({"token": f"hub-token-{len(app.made)}"}), 201

    env.setenv("AGENT_PLATFORM_JUPYTER_URL", _serve(app))
    env.setenv("AGENT_PLATFORM_JUPYTER_AUTH", "jwt")
    env.delenv("AGENT_PLATFORM_JUPYTER_JWT_COOKIE", raising=False)
    hub_auth.forget()
    yield app
    hub_auth.forget()


@pytest.fixture
def agent(env):  # noqa: F811
    """The agent: everything that reached it (``got``), and a route and a turn that reach the hub as their caller."""
    app = Flask("agent")
    app.got = []

    def reach():
        try:
            user = agent_api._require_user()
        except identity.IdentityError as exc:
            return agent_api._identity_error_response(exc)
        reset = identity.set_user(user)
        try:
            got = pj.settings()
            return jsonify({"hub": got and got[1:]})
        except HubError as exc:
            return jsonify({"error": str(exc), "kind": type(exc).__name__, "then": hub_kernel.allowed()})
        finally:
            identity.reset_user(reset)

    app.route("/agent/thing", methods=["GET", "POST"])(reach)
    app.before_request(lambda: app.got.append((request.path, dict(request.headers), request.get_data(as_text=True))))
    env.setenv(internal_routes.TOKEN_ENV, GW_TOKEN)
    env.setenv("AGENT_MODE", "token")
    app.register_blueprint(internal_routes.make_blueprint(reach))
    app.at = _serve(app)
    return app


@pytest.fixture
def front(env, agent):  # noqa: F811
    env.setenv("AGENT_GATEWAY_AGENT_URL", agent.at)
    env.setenv("JWT_ACCESS_TOKEN_SECRET", SECRET)
    env.setenv("AGENT_GATEWAY_SIGNIN", "1")
    front_server.app.at = _serve(front_server.app)
    env.setenv(hub_auth.FRONT_ENV, front_server.app.at + "/")
    client = front_server.app.test_client()
    client.set_cookie(COOKIE, signed_in())
    return client


def ticket(agent) -> str:
    return agent.got[-1][1][internal_routes.HUB_HEADER]


def ask(front_at, body, tok=GW_TOKEN):
    return requests.post(front_at + hub_auth.FRONT_PATH, data=body, headers={internal_routes.TOKEN_HEADER: tok}, timeout=20)


def test_a_users_hub_token_is_made_at_the_gateway(front, agent, hub):
    turn = front.post("/agent/chat/stream", json={"userQuery": "q"})
    assert turn.get_json() == {"hub": ["iguide-user-7", "hub-token-1"]}
    assert front.get("/agent/thing").get_json() == {"hub": ["iguide-user-7", "hub-token-1"]}, "one for all their requests"
    assert [name for name, _ in hub.made] == ["iguide-user-7"]
    platform = front.get_cookie(COOKIE).value
    assert [path for path, *_ in agent.got] == ["/internal/agent/chat/stream", "/agent/thing"]
    assert platform not in json.dumps(agent.got), "the agent is given neither the platform's token"
    assert "hub-token" not in json.dumps(agent.got), "nor, before it asks, the hub's"


def test_each_user_reaches_the_hub_as_themselves(front, agent, hub):
    assert front.get("/agent/thing").get_json() == {"hub": ["iguide-user-7", "hub-token-1"]}
    first = ticket(agent)
    front.set_cookie(COOKIE, signed_in(OTHER))
    assert front.get("/agent/thing").get_json() == {"hub": ["iguide-user-8", "hub-token-2"]}
    at = front_server.app.at
    assert ask(at, first).json() == {"user": "iguide-user-7", "token": "hub-token-1"}
    assert ask(at, ticket(agent)).json() == {"user": "iguide-user-8", "token": "hub-token-2"}


def test_only_an_agent_with_a_users_ticket_gets_their_token(front, agent, hub, monkeypatch):
    front.get("/agent/thing")
    at, given = front_server.app.at, ticket(agent)
    assert ask(at, given, tok="guess").status_code == ask(at, given, tok="").status_code == 404
    for wrong in ("", USER, given[:-4], Fernet(Fernet.generate_key()).encrypt(json.dumps([USER, "x"]).encode())):
        assert ask(at, wrong).status_code == 410
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):            # the deployment's way out, not the way in
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    reset = identity.set_user(identity.User(id=USER, role=4, ticket=given))
    try:
        assert pj.settings()[1:] == ("iguide-user-7", "hub-token-1")
        monkeypatch.setattr(hub_tokens, "_SEAL", Fernet(Fernet.generate_key()))    # a new front
        with pytest.raises(HubError, match="ask again in a new message"):
            pj.settings()
    finally:
        identity.reset_user(reset)


def test_a_ticket_ends(front, agent, hub):
    front.get("/agent/thing")
    given, seal = ticket(agent), hub_tokens._SEAL
    old = seal.encrypt_at_time(seal.decrypt(given), seal.extract_timestamp(given) - hub_tokens.TICKET_SECONDS - 5)
    assert ask(front_server.app.at, given).status_code == 200
    assert ask(front_server.app.at, old).status_code == 410


def test_what_the_hub_says_reaches_the_user(front, agent, hub):
    hub.open = False
    got = front.get("/agent/thing").get_json()["error"]
    assert "did not accept the platform sign-in" in got and "https://platform.example/login" in got
    assert front.get_cookie(COOKIE).value not in got


def test_whom_the_hub_turns_away_brings_no_ticket_until_they_sign_in_again(front, agent, hub):
    """The agent then treats them as someone without a hub (stage 368), and the hub is asked once in ten minutes."""
    brought = lambda: agent.got[-1][1].get(internal_routes.HUB_HEADER)  # noqa: E731
    hub.open = False
    first = front.get("/agent/thing").get_json()
    assert brought() and ask(front_server.app.at, brought()).status_code == 403
    assert "did not accept the platform sign-in" in first["error"] and first["kind"] == "Refused"
    assert first["then"] == first["error"], "for the rest of this turn, whose ticket the agent still has"
    hub.open = True
    assert front.get("/agent/thing").get_json() == {"hub": None} and brought() is None
    assert front.post("/agent/chat/stream", json={"userQuery": "q"}).get_json() == {"hub": None} and brought() is None
    front.set_cookie(COOKIE, signed_in(OTHER))
    assert front.get("/agent/thing").get_json() == {"hub": ["iguide-user-8", "hub-token-1"]}, "nobody else is meant"
    front.set_cookie(COOKIE, signed_in(iat=1))
    assert front.get("/agent/thing").get_json() == {"hub": ["iguide-user-7", "hub-token-2"]}


def test_a_hub_with_trouble_of_its_own_turns_nobody_away(front, agent, hub, env):  # noqa: F811
    env.setenv("AGENT_PLATFORM_JUPYTER_URL", "http://127.0.0.1:9")
    for _ in range(2):
        got = front.get("/agent/thing").get_json()
        assert "could not be reached" in got["error"] and got["kind"] == "HubError" and got["then"] is None
        assert ask(front_server.app.at, ticket(agent)).status_code == 502


def test_the_platforms_sign_in_stops_at_the_front(front, agent, env):  # noqa: F811
    front.set_cookie("jwt-refresh-token-dev", "r.e.f")
    front.set_cookie("theme", "dark")
    front.set_cookie("iguide_try", "may-read")
    seen = lambda name: agent.got[-1][1].get(name)  # noqa: E731
    front.get("/agent/thing", headers={"Authorization": f"Bearer {signed_in()}"})
    assert seen("Cookie") == "iguide_try=may-read" and seen("Authorization") is None
    front.delete_cookie("iguide_try")
    front.get("/agent/thing", headers={"Authorization": "Bearer an-api-key", "X-API-KEY": "k"})
    assert seen("Cookie") is None and seen("Authorization") == "Bearer an-api-key" and seen("X-Api-Key") == "k"
    env.setenv("AGENT_MODE", "dev")             # there the agent reads the token itself (admin mode, stage 172)
    front.get("/agent/thing", headers={"Authorization": f"Bearer {signed_in()}"})
    assert signed_in() in seen("Cookie") and signed_in() in seen("Authorization")


def test_the_agent_keeps_the_cookies_it_sets():
    root = Path(__file__).resolve().parents[2]
    files = [f for part in ("api", "agent_runtime") for f in (root / part).rglob("*.py")]
    names = {n for f in files for n in re.findall(r"""\.set_cookie\(\s*["']([\w-]+)""", f.read_text(encoding="utf-8"))}
    assert names == front_server._AGENT_COOKIES


def test_a_ticket_goes_only_where_there_is_a_hub_and_a_user(front, agent, hub):
    def sent():
        front.get("/agent/thing", headers={internal_routes.HUB_HEADER: "a-clients-own"})
        return agent.got[-1][1].get(internal_routes.HUB_HEADER)

    assert sent() not in (None, "a-clients-own")
    # One account that everybody shares; a hub that would be sent a token in clear.
    for name, value in (("AGENT_PLATFORM_JUPYTER_AUTH", ""), ("AGENT_PLATFORM_JUPYTER_URL", "http://hub.example.org")):
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv(name, value)
            assert sent() is None and ask(front_server.app.at, "x").status_code == 404
    front.delete_cookie(COOKIE)
    assert sent() is None


def test_compose_tells_the_agent_where_the_front_is():
    services = yaml.safe_load((Path(__file__).resolve().parents[2] / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    port = re.search(r"0\.0\.0\.0:(\d+)", " ".join(services["gateway"]["command"]))[1]
    assert f"{hub_auth.FRONT_ENV}=http://gateway:{port}" in services["agent-api"]["environment"]


def test_without_sign_in_at_the_front_a_turn_reaches_the_hub_too(front, agent, hub, env):  # noqa: F811
    env.delenv("AGENT_GATEWAY_SIGNIN")
    assert front.post("/agent/chat/stream", json={"userQuery": "q"}).get_json() == {"hub": ["iguide-user-7", "hub-token-1"]}
    assert front.get("/agent/thing").get_json() == {"hub": ["iguide-user-7", "hub-token-1"]}, \
        "and on a route that is only forwarded the agent has the user's sign-in, as before"
