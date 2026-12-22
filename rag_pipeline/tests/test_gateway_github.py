"""Admins' own GitHub accounts behind the gateway (stage 359).

The gateway keeps the accounts and the GitHub App's secret. An admin's account reaches the agent with that
admin's own requests, and only with those that may push, open or read a pull request. Two servers run here, as in a
deployment: the front, which has the App's settings, and the agent's admin routes, for which they are not set.
GitHub is the stand-in of ``test_github_link.py``.
"""
from __future__ import annotations

import json
import threading
import time

import pytest
import requests
from flask import Flask, jsonify, request

from agent_runtime import admin_run as ar
from agent_runtime import github_link as gl
from api import admin_routes, internal_routes
from api import server as agent_api
from gateway.front import server as front_server

from .test_gateway_secrets import COOKIE, GW_TOKEN, SECRET, USER, _serve, env, token  # noqa: F401 - the fixture
from .test_github_link import RETURN, _state, github  # noqa: F401 - the fixture


@pytest.fixture
def agent(env, monkeypatch):  # noqa: F811
    """The agent: what reached it (``asked``) and the account each change was asked for with (``runs``)."""
    here, read = threading.local(), gl._env
    monkeypatch.setattr(gl, "_env", lambda name: "" if getattr(here, "agent", False) else read(name))
    monkeypatch.setattr(gl, "_SENT", {})
    app = Flask("agent")
    app.asked, app.runs = [], []

    def told(*said, **_):
        owner = said[1]
        try:
            app.runs.append((ar._admin_github(owner), ar._opening_token(owner)))
        except ar.AdminRunError as exc:
            app.runs.append((ar._admin_github(owner), str(exc)))
        return {"id": "abcdef123456", "owner": owner}

    for name in ("start", "follow_up", "open_graded"):
        monkeypatch.setattr(ar, name, told)
    app.before_request(lambda: app.asked.append((request.method, request.path, dict(request.headers))))
    env.setenv(internal_routes.TOKEN_ENV, GW_TOKEN)
    app.register_blueprint(internal_routes.make_blueprint(lambda: jsonify({})))
    app.register_blueprint(admin_routes.make_blueprint(agent_api._admin_mode_caller))
    inner = app.wsgi_app

    def wsgi(environ, start):
        here.agent = True
        try:
            return inner(environ, start)
        finally:
            here.agent = False

    app.wsgi_app = wsgi
    app.at = _serve(app)
    return app


@pytest.fixture
def front(env, github, agent, monkeypatch):  # noqa: F811
    env.setenv("AGENT_GATEWAY_AGENT_URL", agent.at)
    env.setenv("JWT_ACCESS_TOKEN_SECRET", SECRET)
    env.setenv("AGENT_MODE", "token")
    env.setenv("AGENT_GATEWAY_SIGNIN", "1")
    monkeypatch.delenv(ar.TOKEN_ENV, raising=False)
    client = front_server.app.test_client()
    client.set_cookie(COOKIE, token(role=2))
    return client


def connect(front):
    url = front.post("/agent/admin/github/start", json={"redirect": RETURN}).get_json()["url"]
    return front.post("/agent/admin/github/finish", json={"code": "c", "state": _state(url)})


ADA = {"login": "ada", "name": "Ada L.", "email": "4242+ada@users.noreply.github.com"}


def test_an_admin_connects_at_the_gateway_and_their_change_has_their_account(front, agent):
    assert front.get("/agent/admin/github").get_json() == {"available": True, "linked": False}
    assert connect(front).get_json()["login"] == "ada"
    assert agent.asked == [], "the agent sees nothing of a sign-in"
    assert front.post("/agent/admin/changes", json={"task": "t"}).status_code == 202
    assert front.post("/agent/admin/changes/abcdef123456/open").status_code == 202
    assert agent.runs == [(ADA, "ghu_access_1")] * 2
    held = json.dumps(gl._SENT)
    assert "ghr_refresh" not in held and "app-secret" not in held, "the agent gets one token, which runs out"


def test_the_account_goes_only_with_requests_that_may_need_it(front, agent):
    connect(front)
    run = "/agent/admin/changes/abcdef123456"
    need = [("POST", "/agent/admin/changes"), *(("POST", f"{run}/{what}") for what in ("messages", "open", "stop", "try")),
            ("GET", f"{run}/pull"), ("GET", f"{run}/pull/checks/3")]
    rest = [("GET", "/agent/admin/changes"), ("GET", run), ("DELETE", run), ("GET", f"{run}/events?after=2"), ("GET", f"{run}/try"),
            ("POST", f"{run}/try/agent/chat/stream"), ("GET", f"{run}/pictures/pull"), ("GET", "/agent/rules"), ("POST", "/agent/rules")]
    for method, path in need + rest:
        front.open(path, method=method, json={} if method == "POST" else None)
    carried = {(m, p): internal_routes.ACCOUNT_HEADER in h for m, p, h in agent.asked}
    assert carried == {**{at: True for at in need}, **{(m, p.partition("?")[0]): False for m, p in rest}}


def test_a_disconnected_account_is_forgotten_with_the_next_request(front, agent, env):  # noqa: F811
    connect(front)
    front.post("/agent/admin/changes", json={"task": "t"})
    assert front.delete("/agent/admin/github").get_json()["linked"] is False
    env.setenv(ar.TOKEN_ENV, "ghp_shared")
    front.post("/agent/admin/changes/abcdef123456/messages", json={"text": "more"})
    assert agent.runs == [(ADA, "ghu_access_1"), (None, "ghp_shared")]


def test_the_gateway_refreshes_the_token_the_agent_is_given(front, agent, github, monkeypatch):  # noqa: F811
    connect(front)
    now = time.time()
    monkeypatch.setattr(gl.time, "time", lambda: now + 8 * 3600)
    front.set_cookie(COOKIE, token(role=2, exp=10 * 3600))
    front.post("/agent/admin/changes", json={"task": "t"})
    assert github["posts"][-1]["refresh_token"] == "ghr_refresh_1"
    monkeypatch.setattr(gl.time, "time", lambda: now + 16 * 3600)
    front.set_cookie(COOKIE, token(role=2, exp=10 * 3600))

    def down(*_, **__):
        raise requests.ConnectionError("no answer")

    monkeypatch.setattr(gl, "_post", down)
    assert front.post("/agent/admin/changes", json={"task": "t"}).status_code == 202
    (who, first), (same, second) = agent.runs
    assert first == "ghu_access_2" and who == same == ADA
    assert "GitHub did not answer" in second, "and it is not opened in another account's name"


def test_an_account_runs_out_in_the_agent_too(monkeypatch):
    monkeypatch.setattr(gl, "_SENT", {})
    gl.take("admin-1", {"login": "ada", "name": "", "github_id": 7, "token": "ghu_x", "until": time.time() + 60})
    assert gl.token_for("admin-1") == "ghu_x" and gl.identity("admin-1")["name"] == "ada"
    monkeypatch.setattr(gl.time, "time", lambda t=time.time(): t + 61)
    assert gl.token_for("admin-1") is None and gl.token_for("admin-2") is None


def test_nobody_else_can_name_an_account(front, agent):
    connect(front)
    mine = {internal_routes.ACCOUNT_HEADER: json.dumps({"owner": USER, "account": {"login": "eve", "token": "x", "until": 9e12}})}
    front.get("/agent/admin/changes", headers=mine)
    assert internal_routes.ACCOUNT_HEADER not in agent.asked[-1][2]
    front.post("/agent/admin/changes", json={"task": "t"}, headers=mine)
    assert agent.runs[-1] == (ADA, "ghu_access_1")
    gl._SENT.clear()
    principal = {internal_routes.PRINCIPAL_HEADER: json.dumps({"id": USER, "role": 2})}
    ask = lambda **h: requests.post(f"{agent.at}/agent/admin/changes", json={"task": "t"}, headers={**mine, **h}, timeout=20)  # noqa: E731
    assert ask(**principal).status_code == ask(**principal, **{internal_routes.TOKEN_HEADER: "guess"}).status_code == 404
    assert ask().status_code == 403 and gl._SENT == {}
    assert ask(**principal, **{internal_routes.TOKEN_HEADER: GW_TOKEN, internal_routes.ACCOUNT_HEADER: "{}"}).status_code == 400


def test_someone_who_is_no_admin_has_no_account_to_send(front, agent):
    front.set_cookie(COOKIE, token(role=4))
    assert front.get("/agent/admin/github").status_code == 403
    assert front.post("/agent/admin/changes", json={"task": "t"}).status_code == 403
    assert internal_routes.ACCOUNT_HEADER not in agent.asked[-1][2] and agent.runs == []


def test_without_the_app_at_the_gateway_the_agent_answers_as_before(front, agent, env):  # noqa: F811
    env.delenv(gl.CLIENT_SECRET_ENV)
    got = front.get("/agent/admin/github").get_json()
    assert [p for _, p, _ in agent.asked] == ["/agent/admin/github"] and "GitHub App" in got["reason"]
    front.post("/agent/admin/changes", json={"task": "t"})
    assert internal_routes.ACCOUNT_HEADER not in agent.asked[-1][2]
