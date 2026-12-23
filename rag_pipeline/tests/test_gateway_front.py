"""Gateway G3a: sign-in at the gateway's front, the agent's internal turn route, the relay
(docs/agent-architecture-changes.md, Stage G3a).

The front answers ``/agent/chat/stream`` with the agent's own functions and forwards everything
else; the agent's internal route exists only with ``AGENT_GATEWAY_TOKEN`` and trusts the principal
the front sends. With the token unset, nothing on the agent changes.
"""
from __future__ import annotations

import json
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

jwt = pytest.importorskip("jwt")
pytest.importorskip("flask")
requests = pytest.importorskip("requests")

from flask import Flask, jsonify  # noqa: E402

import api.server as server  # noqa: E402
from agent_runtime import identity  # noqa: E402
from api import internal_routes  # noqa: E402

SECRET = "s" * 64
COOKIE = "jwt-access-token-dev"
GW_TOKEN = "gw-token-for-tests"


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("JWT_ACCESS_TOKEN_SECRET", SECRET)
    monkeypatch.setenv("JWT_ACCESS_TOKEN_NAME", COOKIE)
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    for name in ("AGENT_MIN_ROLE", "AGENT_TOKEN_STRICT", "AGENT_MODE", "DEMO_MODE",
                 "AGENT_CHAT_API_KEY", "AGENT_CHAT_ONLY_KEYS", "AGENT_CHAT_ONLY_SOURCES",
                 internal_routes.TOKEN_ENV, "AGENT_DAILY_CREDIT_LIMIT"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def token(*, id="http://cilogon.org/serverE/users/7", role=4):
    return jwt.encode({"id": id, "role": role, "exp": int(time.time()) + 3600}, SECRET,
                      algorithm="HS256")


# --- the agent's side ------------------------------------------------------------------------

def test_off_by_default_no_internal_route():
    assert not internal_routes.enabled()
    assert not any(r.rule.startswith("/internal/") for r in server.app.url_map.iter_rules())
    assert internal_routes.forwarded_caller() is None


def _internal_app():
    """A Flask app with the internal blueprint over a view that reports what the agent's own
    helpers decide about the caller."""
    app = Flask("t")

    def view():
        user = server._require_user()
        server._require_agent_chat_api_key(user)
        return jsonify({"user": getattr(user, "id", None), "role": getattr(user, "role", None)})

    app.register_blueprint(internal_routes.make_blueprint(view))
    return app.test_client()


def _post_internal(client, principal="null", tok=GW_TOKEN):
    return client.post("/internal/agent/chat/stream", json={},
                       headers={internal_routes.TOKEN_HEADER: tok,
                                internal_routes.PRINCIPAL_HEADER: principal})


def test_internal_route_trusts_the_gateway_principal(env):
    env.setenv(internal_routes.TOKEN_ENV, GW_TOKEN)
    env.setenv("AGENT_MODE", "token")
    env.setenv("AGENT_CHAT_API_KEY", "service-key")      # gated at the gateway, not here
    client = _internal_app()
    r = _post_internal(client, json.dumps({"id": "u-42", "role": 4}))
    assert r.status_code == 200 and r.get_json() == {"user": "u-42", "role": 4}
    # A service-key or anonymous caller the gateway let through: no user, and no second gate.
    r = _post_internal(client, "null")
    assert r.status_code == 200 and r.get_json() == {"user": None, "role": None}
    # Outside the route the helpers are what they were: token mode with no cookie is refused.
    with server.app.test_request_context("/agent/chat/stream", method="POST"):
        with pytest.raises(identity.IdentityError):
            server._require_user()


def test_internal_route_refusals(env):
    env.setenv(internal_routes.TOKEN_ENV, GW_TOKEN)
    client = _internal_app()
    assert _post_internal(client, tok="wrong").status_code == 404     # not 401: no oracle
    assert _post_internal(client, tok="").status_code == 404
    for bad in ('{"id": ""}', '{"id": "u", "role": "1"}', '{"id": "u", "role": true}',
                "[1]", "not json"):
        assert _post_internal(client, bad).status_code == 400, bad


def test_internal_route_absent_without_the_token(env):
    client = _internal_app()
    assert _post_internal(client).status_code == 404


# --- the front ----------------------------------------------------------------------------------

class _FakeAgent:
    """What the front talks to: records each request and answers the internal route with an SSE
    stream that begins with a turn event, as the agent's does."""

    def __init__(self):
        self.calls = []
        self.app = Flask("fake-agent")

        @self.app.route("/internal/agent/chat/stream", methods=["POST"])
        def internal():
            from flask import Response, request
            self.calls.append({"headers": dict(request.headers), "body": request.get_json()})

            def gen():
                yield 'event: turn\ndata: {"turn_id": "0123456789abcdef0123456789abcdef"}\n\n'
                yield 'event: answer\ndata: {"answer": "hi"}\n\n'
            return Response(gen(), mimetype="text/event-stream",
                            headers={"Access-Control-Allow-Origin": "https://agent-copy"})

        @self.app.route("/agent/conversations", methods=["GET"])
        def conversations():
            from flask import request
            self.calls.append({"headers": dict(request.headers), "path": request.full_path})
            resp = jsonify({"cookie": request.cookies.get(COOKIE)})
            resp.set_cookie("a", "1")
            resp.set_cookie("b", "2")
            return resp, 207


def _serve(app) -> str:
    from werkzeug.serving import make_server

    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_port}"


@pytest.fixture
def front(env):
    from gateway.front import server as front_server

    fake = _FakeAgent()
    env.setenv("AGENT_GATEWAY_AGENT_URL", _serve(fake.app))
    env.setenv(internal_routes.TOKEN_ENV, GW_TOKEN)
    return front_server.app.test_client(), fake


def _stream(client, body, cookie=None, headers=None):
    if cookie:
        client.set_cookie(COOKIE, cookie)
    return client.post("/agent/chat/stream", json=body, headers=headers or {})


def test_front_forwards_the_turn_with_the_principal_and_registers_it(front, env):
    from gateway import turns

    client, fake = front
    env.setenv("AGENT_MODE", "token")
    r = _stream(client, {"userQuery": "hi", "mapState": {"layers": [{"id": "l1", "label": "x"}]}},
                cookie=token())
    body = r.get_data()
    assert r.status_code == 200 and b"event: turn" in body and b'"answer": "hi"' in body
    call = fake.calls[-1]
    assert call["headers"]["X-Iguide-Gateway-Token"] == GW_TOKEN
    assert json.loads(call["headers"]["X-Iguide-Principal"]) == {
        "id": "http://cilogon.org/serverE/users/7", "role": 4}
    assert call["body"]["chatOnly"] is False and call["body"]["mapState"]["layers"][0]["id"] == "l1"
    assert "createMode" not in call["body"]
    assert turns.lookup("0123456789abcdef0123456789abcdef") == {
        "user": "http://cilogon.org/serverE/users/7"}
    # The agent's CORS header does not come through twice.
    assert r.headers.get("Access-Control-Allow-Origin") != "https://agent-copy"


def test_front_refuses_exactly_as_the_agent_does(front, env):
    client, fake = front
    env.setenv("AGENT_MODE", "token")
    r = _stream(client, {"userQuery": "hi"})
    with server.app.test_request_context("/agent/chat/stream", method="POST"):
        try:
            server._require_user()
        except identity.IdentityError as exc:
            agent_resp, agent_status = server._identity_error_response(exc)
    assert r.status_code == agent_status and r.get_json() == agent_resp.get_json()
    assert fake.calls == []                                   # nothing reached the agent
    env.setenv("AGENT_MODE", "dev")
    env.setenv("AGENT_CHAT_API_KEY", "k")
    r = _stream(client, {"userQuery": "hi"})
    assert r.status_code == 403 and r.get_json() == {"error": "Forbidden: invalid API key."}


@pytest.mark.parametrize("body", ["", "userQuery=hi", "[1]", "null"])
def test_front_refuses_a_body_that_is_no_json_object_as_the_agent_does(front, env, body):
    client, fake = front
    env.setenv("AGENT_MODE", "local")
    theirs = server.app.test_client()
    answers = [c.post("/agent/chat/stream", data=body, content_type="application/json") for c in (client, theirs)]
    assert [a.status_code for a in answers] == [400, 400]
    assert answers[0].get_json() == answers[1].get_json() and "JSON object" in answers[0].get_json()["error"]
    assert fake.calls == []


@pytest.mark.parametrize("storage", ["", "1"])
def test_a_field_that_the_agent_refuses_is_refused_through_the_front(front, env, storage):
    """The front leaves such a request to the agent, and passes its answer on with the status. The turn did
    not begin, so its key names none."""
    client, _ = front
    env.setenv("AGENT_MODE", "local")
    env.setenv("AGENT_GATEWAY_STORAGE", storage)
    agent = Flask("agent")
    agent.register_blueprint(internal_routes.make_blueprint(server.agent_chat_stream))
    env.setenv("AGENT_GATEWAY_AGENT_URL", _serve(agent))
    key = "k" * 20 + (storage or "0")
    answer = _stream(client, {"userQuery": "hi", "filePaths": ["crimes.csv"], "turnKey": key})
    assert answer.status_code == 400 and "/agent/files/upload" in answer.get_json()["error"]
    assert client.get(f"/agent/chat/turns?keys={key}").get_json() == {"turns": {}}


def test_front_refuses_an_over_limit_user_before_the_agent(front, env):
    from agent_runtime import usage_limit

    client, fake = front
    env.setenv("AGENT_MODE", "token")
    env.setenv("AGENT_DAILY_CREDIT_LIMIT", "0.000001")
    usage_limit.charge("http://cilogon.org/serverE/users/7", usd=1.0)
    r = _stream(client, {"userQuery": "hi"}, cookie=token())
    text = r.get_data(as_text=True)
    assert text.startswith("event: error") and "daily_limit" in text
    assert fake.calls == []


def test_front_decides_chat_only_create_mode_and_map_state(front, env):
    client, fake = front
    # Local mode, no user: createMode is the user's own toggle and is kept.
    env.setenv("AGENT_MODE", "local")
    _stream(client, {"userQuery": "q", "createMode": True})
    assert fake.calls[-1]["body"]["createMode"] is True
    # A chat-only key: chat-only decided here, createMode and mapState dropped.
    env.setenv("AGENT_CHAT_ONLY_KEYS", "platform-key")
    _stream(client, {"userQuery": "q", "createMode": True, "mapState": {"layers": []}},
            headers={"X-API-KEY": "platform-key"})
    b = fake.calls[-1]["body"]
    assert b["chatOnly"] is True and "createMode" not in b and "mapState" not in b
    # A service-key caller: no user to own a draft.
    env.delenv("AGENT_CHAT_ONLY_KEYS")
    env.setenv("AGENT_MODE", "dev")
    env.setenv("AGENT_CHAT_API_KEY", "svc")
    _stream(client, {"userQuery": "q", "create_mode": "true"}, headers={"X-API-KEY": "svc"})
    assert "createMode" not in fake.calls[-1]["body"] and "create_mode" not in fake.calls[-1]["body"]
    # Token mode, signed in: kept.
    env.delenv("AGENT_CHAT_API_KEY")
    env.setenv("AGENT_MODE", "token")
    _stream(client, {"userQuery": "q", "createMode": True}, cookie=token())
    assert fake.calls[-1]["body"]["createMode"] is True


def test_front_forwards_other_routes_unchanged(front):
    client, fake = front
    client.set_cookie(COOKIE, "abc")
    r = client.get("/agent/conversations?limit=3", headers={"X-Real-IP": "203.0.113.9"})
    assert r.status_code == 207 and r.get_json() == {"cookie": "abc"}
    assert sorted(r.headers.getlist("Set-Cookie"))[0].startswith("a=1")
    assert len(r.headers.getlist("Set-Cookie")) == 2
    call = fake.calls[-1]
    assert call["path"] == "/agent/conversations?limit=3"
    assert call["headers"]["X-Real-Ip"] == "203.0.113.9"


def test_front_says_when_the_agent_is_down(front, env):
    client, _ = front
    env.setenv("AGENT_GATEWAY_AGENT_URL", "http://127.0.0.1:9")
    assert client.get("/agent/conversations").status_code == 502
    assert _stream(client, {"userQuery": "q"}).status_code == 502


def test_turn_registry_rejects_odd_ids(tmp_path):
    from gateway import turns

    assert not turns.register("../../etc/passwd", None)
    assert turns.lookup("../x") is None and turns.lookup(None) is None
    assert turns.register("abcdef0123456789", None) and turns.lookup("abcdef0123456789") == {
        "user": None}
