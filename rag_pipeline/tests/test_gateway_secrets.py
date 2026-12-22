"""Gateway G3d: the agent's secrets out (docs/agent-architecture-changes.md, Stage G3d).

Three things let the agent run with no signing secret, no OpenSearch credential and no model key:
the gateway's sign-in believed on every forwarded route, the search proxy, and (G1) the model
proxy. ``AGENT_GATEWAY_NO_SECRETS=1`` makes the agent refuse to start while it still holds one.
"""
from __future__ import annotations

import asyncio
import base64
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
pytest.importorskip("requests")

from flask import Flask, jsonify, request as flask_request  # noqa: E402

import api.server as server  # noqa: E402
from agent_runtime import identity, pushed_memory  # noqa: E402
from api import internal_routes  # noqa: E402

SECRET = "s" * 64
COOKIE = "jwt-access-token-dev"
GW_TOKEN = "gw-token-for-tests"
USER = "http://cilogon.org/serverE/users/7"


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("JWT_ACCESS_TOKEN_NAME", COOKIE)
    for name in ("AGENT_MIN_ROLE", "AGENT_TOKEN_STRICT", "AGENT_MODE", "DEMO_MODE",
                 "AGENT_CHAT_API_KEY", "AGENT_CHAT_ONLY_KEYS", "AGENT_CHAT_ONLY_SOURCES",
                 internal_routes.TOKEN_ENV, internal_routes.NO_SECRETS_ENV, "AGENT_GATEWAY_SIGNIN",
                 "AGENT_GATEWAY_STORAGE", "AGENT_TOKEN_VERIFY", "AGENT_SEARCH_PROXY_INDICES",
                 "OPENSEARCH_NODE", "OPENSEARCH_INDEX", "SEARCH_TIER", "PLATFORM_TIER",
                 *internal_routes.SECRET_NAMES, "OPENSEARCH_USERNAME"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def token(*, role=4, exp=3600):
    return jwt.encode({"id": USER, "role": role, "exp": int(time.time()) + exp}, SECRET,
                      algorithm="HS256")


# --- the boot check --------------------------------------------------------------------------

def test_no_secrets_flag_refuses_a_process_that_still_holds_one(env):
    internal_routes.assert_no_secrets()                       # flag off: never refuses
    env.setenv("JWT_ACCESS_TOKEN_SECRET", SECRET)
    env.setenv("LUMEN_API_KEY", "real-key")
    internal_routes.assert_no_secrets()
    env.setenv(internal_routes.NO_SECRETS_ENV, "1")
    env.setenv(internal_routes.TOKEN_ENV, GW_TOKEN)
    with pytest.raises(RuntimeError) as exc:
        internal_routes.assert_no_secrets()
    assert "JWT_ACCESS_TOKEN_SECRET" in str(exc.value) and "LUMEN_API_KEY" in str(exc.value)
    assert SECRET not in str(exc.value) and "real-key" not in str(exc.value)   # names only
    env.delenv("JWT_ACCESS_TOKEN_SECRET")
    env.setenv("LUMEN_API_KEY", "sk-model-proxy-placeholder")   # the model proxy's placeholder
    internal_routes.assert_no_secrets()
    env.delenv(internal_routes.TOKEN_ENV)
    with pytest.raises(RuntimeError):                         # nobody could be identified
        internal_routes.assert_no_secrets()


# --- the agent believes the gateway's sign-in on every route -----------------------------------

@pytest.fixture
def agent(env):
    """An agent app with the internal blueprint and one route that asks who its caller is, as the
    agent's routes do. Token mode, and NO signing secret."""
    env.setenv("AGENT_MODE", "token")
    env.setenv(internal_routes.TOKEN_ENV, GW_TOKEN)
    app = Flask("agent")

    @app.route("/agent/thing", methods=["GET"])
    def thing():
        try:
            user = server._require_user()
        except identity.IdentityError as exc:
            return server._identity_error_response(exc)
        try:
            server._require_agent_chat_api_key(user)
        except PermissionError as exc:
            return jsonify({"error": str(exc)}), 403
        return jsonify({"user": getattr(user, "id", None)})

    app.register_blueprint(internal_routes.make_blueprint(lambda: jsonify({})))
    return app.test_client()


def _get(client, principal=None, tok=GW_TOKEN, **headers):
    h = dict(headers)
    if principal is not None:
        h.update({internal_routes.PRINCIPAL_HEADER: principal, internal_routes.TOKEN_HEADER: tok})
    return client.get("/agent/thing", headers=h)


def test_without_the_secret_the_agent_alone_identifies_nobody(agent):
    agent.set_cookie(COOKIE, token())
    r = agent.get("/agent/thing")
    assert r.status_code == 500 and r.get_json()["reason"] == "identity_not_configured"


def test_a_forwarded_route_takes_the_gateways_principal(agent):
    r = _get(agent, json.dumps({"id": USER, "role": 4}))
    assert r.status_code == 200 and r.get_json() == {"user": USER}
    assert internal_routes.forwarded_caller() is None          # reset after the request


def test_a_principal_without_the_gateways_token_is_a_404(agent):
    assert _get(agent, json.dumps({"id": USER, "role": 1}), tok="guess").status_code == 404
    assert _get(agent, json.dumps({"id": USER, "role": 1}), tok="").status_code == 404
    assert _get(agent, "{not json").status_code == 400


def test_a_refusal_is_answered_by_the_agents_route_as_its_own(agent, env):
    env.setenv("JWT_ACCESS_TOKEN_SECRET", SECRET)               # only to produce the real errors
    cases = [identity.TokenMissing("no access token presented"),
             identity.TokenExpired("Signature has expired"),
             identity.TokenInvalid("bad"), identity.InsufficientRole(8, 4)]
    env.delenv("JWT_ACCESS_TOKEN_SECRET")
    for exc in cases:
        with server.app.test_request_context("/"):
            want_body, want_status = server._identity_error_response(exc)
        r = _get(agent, internal_routes.refusal_header(exc))
        assert (r.status_code, r.get_json()) == (want_status, want_body.get_json()), exc
    # An unknown refusal is still a refusal.
    assert _get(agent, json.dumps({"refused": {"type": "Surprise"}})).status_code == 403


def test_the_key_gate_still_runs_in_the_agent_on_a_forwarded_route(agent, env):
    env.setenv("AGENT_MODE", "dev")
    env.setenv("AGENT_CHAT_API_KEY", "k")
    assert _get(agent, "null").status_code == 403
    assert _get(agent, "null", **{"X-API-KEY": "k"}).status_code == 200


# --- the front signs in for forwarded routes ---------------------------------------------------

def _serve(app) -> str:
    from werkzeug.serving import make_server

    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_port}"


@pytest.fixture
def front(env):
    from gateway.front import server as front_server

    calls = []
    fake = Flask("fake-agent")

    @fake.route("/agent/<path:rest>", methods=["GET", "POST"])
    def anything(rest):
        calls.append({"path": rest, "headers": dict(flask_request.headers)})
        return {"from": "agent"}, 200

    env.setenv("AGENT_GATEWAY_AGENT_URL", _serve(fake))
    env.setenv(internal_routes.TOKEN_ENV, GW_TOKEN)
    env.setenv("JWT_ACCESS_TOKEN_SECRET", SECRET)               # the FRONT holds it
    env.setenv("AGENT_MODE", "token")
    return front_server.app.test_client(), calls


def test_front_sends_no_principal_unless_signin_is_on_and_never_a_clients(front):
    client, calls = front
    client.set_cookie(COOKIE, token())
    client.get("/agent/rules", headers={"X-Iguide-Principal": json.dumps({"id": "x", "role": 1}),
                                        "X-Iguide-Gateway-Token": "guess"})
    h = {k.lower(): v for k, v in calls[-1]["headers"].items()}
    assert "x-iguide-principal" not in h and "x-iguide-gateway-token" not in h


def test_front_signs_in_and_forwards_the_principal_or_the_refusal(front, env):
    client, calls = front
    env.setenv("AGENT_GATEWAY_SIGNIN", "1")
    client.set_cookie(COOKIE, token())
    client.get("/agent/rules", headers={"X-Iguide-Principal": json.dumps({"id": "x", "role": 1})})
    h = {k.lower(): v for k, v in calls[-1]["headers"].items()}
    assert json.loads(h["x-iguide-principal"]) == {"id": USER, "role": 4}
    assert h["x-iguide-gateway-token"] == GW_TOKEN
    client.set_cookie(COOKIE, token(exp=-3600))
    client.get("/agent/rules")
    h = {k.lower(): v for k, v in calls[-1]["headers"].items()}
    assert json.loads(h["x-iguide-principal"])["refused"]["type"] == "TokenExpired"


def test_front_answers_whoami_itself_when_signin_is_on(front, env):
    client, calls = front
    client.set_cookie(COOKIE, token())
    assert client.get("/agent/whoami").get_json() == {"from": "agent"}
    env.setenv("AGENT_GATEWAY_SIGNIN", "1")
    n = len(calls)
    body = client.get("/agent/whoami").get_json()
    assert len(calls) == n and body.get("user", {}).get("id") == USER


def test_the_front_takes_a_request_for_access_from_someone_the_agent_refuses(front, env):
    """Stage 365. With sign-in on, the agent is told that this caller is refused, so it could not take it."""
    from agent_runtime import access

    client, calls = front
    env.setenv("AGENT_GATEWAY_SIGNIN", "1")
    client.set_cookie(COOKIE, token(role=8))
    asked = client.post("/agent/access/requests", json={"note": "Gus, hydrology"})
    assert asked.status_code == 201 and calls == []
    assert client.get("/agent/admin/people").status_code == 403, "answered here, and only to an admin"
    client.set_cookie(COOKIE, token(role=2))
    assert [p["id"] for p in client.get("/agent/admin/people").get_json()["people"]] == [USER]
    client.put("/agent/admin/people", json={"id": USER, "rights": ["use"]})
    client.set_cookie(COOKIE, token(role=8))
    assert client.get("/agent/whoami").get_json()["permitted"] is True and calls == []
    client.get("/agent/rules")
    told = {k.lower(): v for k, v in calls[-1]["headers"].items()}["x-iguide-principal"]
    assert json.loads(told) == {"id": USER, "role": 8}, "and the agent, which reads the same list, lets them in"
    assert access.may(identity.User(id=USER, role=8), "use")


# --- the gateway's ownership check is not repeated by the agent --------------------------------

def test_assert_owner_skips_only_the_id_the_gateway_checked(monkeypatch):
    from rag_pipeline import memory_module

    reads = []
    monkeypatch.setattr(memory_module, "_raw_memory",
                        lambda mid: reads.append(mid) or {"owner_id": "someone-else"})
    tok_user = identity.set_user(identity.User(id=USER, role=4))
    tok = pushed_memory.push(pushed_memory.PushedTurn(memory_id="conv-1", checked="conv-1"))
    try:
        memory_module.assert_owner("conv-1")                    # vouched for: no read
        assert reads == []
        with pytest.raises(memory_module.MemoryAccessDenied):
            memory_module.assert_owner("conv-2")                # any other id is still checked
        pushed_memory.reset(tok)
        tok = pushed_memory.push(pushed_memory.PushedTurn(memory_id="conv-1"))
        with pytest.raises(memory_module.MemoryAccessDenied):
            memory_module.assert_owner("conv-1")                # and nothing the gateway did not check
    finally:
        pushed_memory.reset(tok)
        identity.reset_user(tok_user)


# --- the search proxy --------------------------------------------------------------------------

def test_search_proxy_policy(env):
    from gateway.search_proxy import policy

    env.setenv("OPENSEARCH_INDEX", "kb-index")
    for method, path in [("POST", "/kb-index/_search"), ("GET", "/kb-index/_search"),
                         ("GET", "/iguide_agent_datasets,iguide_agent_method_units/_search"),
                         ("GET", "/iguide_agent_datasets/_doc/abc"), ("HEAD", "/kb-index"),
                         ("GET", "/kb-index/_mapping"), ("POST", "/_search/scroll"),
                         ("DELETE", "/_search/scroll"), ("GET", "/"), ("HEAD", "/")]:
        assert policy.refusal(method, path) is None, (method, path)
    for method, path in [("POST", "/chat_memory/_search"), ("GET", "/chat_traces/_doc/x"),
                         ("POST", "/kb-index,chat_memory/_search"), ("POST", "/_search"),
                         ("POST", "/_msearch"), ("POST", "/_mget"), ("POST", "/_all/_search"),
                         ("POST", "/kb-*/_search"), ("POST", "/*/_search"),
                         ("PUT", "/kb-index/_doc/1"), ("POST", "/kb-index/_doc"),
                         ("POST", "/kb-index/_update/1"), ("DELETE", "/kb-index"),
                         ("POST", "/kb-index/_delete_by_query"), ("POST", "/_bulk"),
                         ("GET", "/_cat/indices"), ("GET", "/_cluster/settings"),
                         ("PUT", "/kb-index/_mapping"), ("POST", "/other/_search"),
                         ("DELETE", "/")]:
        assert policy.refusal(method, path), (method, path)
    # The conversation store stays refused even when someone lists it.
    env.setenv("AGENT_SEARCH_PROXY_INDICES", "kb-index,chat_memory,chat_*")
    assert policy.refusal("POST", "/chat_memory/_search")
    assert policy.refusal("POST", "/kb-index/_search") is None


def test_search_proxy_refuses_a_body_that_reads_another_index(env):
    from gateway.search_proxy import policy

    env.setenv("OPENSEARCH_INDEX", "kb-index")
    assert policy.body_refusal(b"") is None
    assert policy.body_refusal(json.dumps({"query": {"match": {"title": "dams"}}}).encode()) is None
    lookup = {"query": {"terms": {"id": {"index": "chat_memory", "id": "conv-1",
                                         "path": "chat_history.answer"}}}}
    assert "chat_memory" in policy.body_refusal(json.dumps(lookup).encode())
    lookup["query"]["terms"]["id"]["index"] = "kb-index"
    assert policy.body_refusal(json.dumps(lookup).encode()) is None
    assert policy.body_refusal(b"{not json")


@pytest.fixture
def search_proxy(env):
    """The proxy in front of a stand-in cluster that records what reaches it."""
    import uvicorn
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    from gateway.search_proxy import server as proxy

    seen = []

    async def cluster(request):
        seen.append({"method": request.method, "path": request.url.path,
                     "auth": request.headers.get("authorization"),
                     "body": (await request.body()).decode()})
        if request.url.path == "/":
            return JSONResponse({"version": {"number": "2.11.0", "distribution": "opensearch"}})
        return JSONResponse({"hits": {"total": {"value": 1}, "hits": [{"_id": "d1", "_source": {
            "title": "National Inventory of Dams"}}]}})

    def serve(app):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(8)
        srv = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="off"))
        threading.Thread(target=lambda: asyncio.run(srv.serve(sockets=[sock])), daemon=True).start()
        for _ in range(500):
            if srv.started:
                break
            time.sleep(0.01)
        return f"http://127.0.0.1:{sock.getsockname()[1]}", srv

    cluster_url, s1 = serve(Starlette(routes=[
        Route("/", cluster, methods=["GET", "HEAD"]),
        Route("/{path:path}", cluster, methods=["GET", "POST", "PUT", "DELETE", "HEAD"])]))
    env.setattr(proxy, "upstream", lambda: (cluster_url, "kb-reader", "kb-password"))
    env.setattr(proxy, "_client", None)
    env.setenv("OPENSEARCH_INDEX", "kb-index")
    proxy_url, s2 = serve(proxy.app)
    yield proxy_url, seen
    s1.should_exit = s2.should_exit = True


def test_the_agents_own_client_searches_through_the_proxy_with_no_credential(search_proxy, env):
    opensearchpy = pytest.importorskip("opensearchpy")
    proxy_url, seen = search_proxy
    # Built exactly as rag_pipeline/search/keyword.py builds it, with no username or password.
    client = opensearchpy.OpenSearch(hosts=[proxy_url], http_auth=None, use_ssl=False,
                                     verify_certs=False, timeout=10, max_retries=0)
    resp = client.search(index="kb-index", body={"query": {"match": {"title": "dams"}}})
    assert resp["hits"]["hits"][0]["_source"]["title"] == "National Inventory of Dams"
    last = seen[-1]
    assert last["path"] == "/kb-index/_search" and "dams" in last["body"]
    # The credential was added by the proxy.
    assert base64.b64decode(last["auth"].split()[1]).decode() == "kb-reader:kb-password"
    n = len(seen)
    for call in (lambda: client.search(index="chat_memory", body={"query": {"match_all": {}}}),
                 lambda: client.index(index="kb-index", id="1", body={"x": 1}),
                 lambda: client.search(index="kb-index", body={"query": {"terms": {"id": {
                     "index": "chat_memory", "id": "c", "path": "chat_history.answer"}}}})):
        with pytest.raises(opensearchpy.exceptions.AuthorizationException) as exc:
            call()
        assert "search proxy refused" in str(exc.value)
    assert len(seen) == n                                       # none of them reached the cluster
