"""Gateway G1, the model proxy (docs/agent-architecture-changes.md, Stage G1).

Two halves. With ``AGENT_MODEL_PROXY_URL`` unset, nothing the agent builds or charges may differ
from before. With it set, the proxy must add the key, charge each call to the user's day, refuse
past the limit and the turn's deadline, keep the Lumen gate, the demo pin and the effort rules,
pass streams through with their usage, and record every call.

The proxy runs in-process on loopback in front of a fake provider, also on loopback, so the suite
stays offline.
"""
from __future__ import annotations

import json
import socket
import threading
import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("uvicorn")
httpx = pytest.importorskip("httpx")

from starlette.applications import Starlette  # noqa: E402
from starlette.requests import Request  # noqa: E402
from starlette.responses import JSONResponse, StreamingResponse  # noqa: E402
from starlette.routing import Route  # noqa: E402

from agent_runtime import model_proxy, model_pricing, usage_limit  # noqa: E402

REAL_KEY = "sk-real-provider-key"
USER = "http://cilogon.org/serverE/users/42"


# --- a fake OpenAI-compatible provider ---------------------------------------------------------

class Fake:
    requests: list = []


async def _fake_chat(request: Request):
    body = json.loads(await request.body())
    Fake.requests.append({"headers": dict(request.headers), "body": body,
                          "path": request.url.path})
    usage = {"prompt_tokens": 1000, "completion_tokens": 500,
             "completion_tokens_details": {"reasoning_tokens": 7}}
    if body.get("stream"):
        async def gen():
            for word in ("Hel", "lo"):
                chunk = {"id": "c", "object": "chat.completion.chunk", "created": 1,
                         "model": body["model"],
                         "choices": [{"index": 0, "delta": {"content": word},
                                      "finish_reason": None}]}
                yield f"data: {json.dumps(chunk)}\n\n".encode()
            end = {"id": "c", "object": "chat.completion.chunk", "created": 1,
                   "model": body["model"],
                   "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
            yield f"data: {json.dumps(end)}\n\n".encode()
            if (body.get("stream_options") or {}).get("include_usage"):
                tail = {"id": "c", "object": "chat.completion.chunk", "created": 1,
                        "model": body["model"], "choices": [], "usage": usage}
                yield f"data: {json.dumps(tail)}\n\n".encode()
            yield b"data: [DONE]\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream")
    return JSONResponse({"id": "x", "object": "chat.completion", "created": 1,
                         "model": body["model"],
                         "choices": [{"index": 0, "finish_reason": "stop",
                                      "message": {"role": "assistant", "content": "OK"}}],
                         "usage": usage})


async def _fake_models(request: Request):
    return JSONResponse({"data": [{"id": "m1"}]})


def _serve(app) -> str:
    import asyncio

    import uvicorn

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(16)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="off"))
    threading.Thread(target=lambda: asyncio.run(server.serve(sockets=[sock])),
                     daemon=True).start()
    for _ in range(500):
        if server.started:
            break
        time.sleep(0.01)
    return f"http://127.0.0.1:{sock.getsockname()[1]}"


@pytest.fixture(scope="module")
def fake_url():
    app = Starlette(routes=[Route("/v1/chat/completions", _fake_chat, methods=["POST"]),
                            Route("/v1/models", _fake_models, methods=["GET"])])
    return _serve(app) + "/v1"


@pytest.fixture(scope="module")
def proxy_url():
    from gateway.model_proxy.server import start_in_thread

    return start_in_thread()


@pytest.fixture
def env(monkeypatch, tmp_path, fake_url, proxy_url):
    """Proxy on, every provider pointed at the fake, a fresh store, a known limit."""
    Fake.requests.clear()
    for name in ("OPENAI_BASE_URL", "LUMEN_URL", "ANVILGPT_URL"):
        monkeypatch.setenv(name, fake_url)
    for name in ("OPENAI_KEY", "LUMEN_API_KEY", "ANVILGPT_KEY"):
        monkeypatch.setenv(name, REAL_KEY)
    for name in ("VLLM_PROXY", "VLLM_API_KEY", "AGENT_LLM_PROVIDER", "DEMO_MODEL",
                 "DEMO_MODEL_PROVIDER", "AGENT_TURN_DEADLINE_SECONDS", "OPENAI_API_KEY",
                 "OPENAI_CHAT_MODEL", "OPENAI_MODEL", "AGENT_MODEL_PRICES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("AGENT_DAILY_CREDIT_LIMIT", "3")
    monkeypatch.setenv("AGENT_MODE", "dev")
    monkeypatch.setenv(model_proxy.PROXY_ENV, proxy_url)
    monkeypatch.setattr(model_proxy, "_held", {"at": 0.0, "providers": None})
    return proxy_url


def _post(url, provider, body, *, user=USER, turn="t1", headers=None):
    h = {model_proxy.USER_HEADER: user or "", model_proxy.TURN_HEADER: turn or "",
         "Authorization": "Bearer " + model_proxy.PLACEHOLDER_KEY, **(headers or {})}
    return httpx.post(f"{url}/{provider}/v1/chat/completions", json=body, headers=h, timeout=10)


def _calls(expect: int = 0):
    """The call records. A streamed call is recorded just after its last chunk reaches the
    client, so wait (briefly) for ``expect`` rows."""
    from gateway.model_proxy import records

    for _ in range(200):
        rows = records.read_calls()
        if len(rows) >= expect:
            return rows
        time.sleep(0.01)
    return records.read_calls()


# --- flags off: exactly as before --------------------------------------------------------------

def test_off_by_default(monkeypatch):
    monkeypatch.delenv(model_proxy.PROXY_ENV, raising=False)
    assert not model_proxy.enabled()
    assert model_proxy.attribution_headers() == {}
    assert model_proxy.endpoint("openai", "k", "https://x/v1") == {"api_key": "k",
                                                                  "base_url": "https://x/v1"}
    assert model_proxy.refusal_from_exception(RuntimeError("x")) is None
    assert model_proxy.provider_for_base("https://api.openai.com/v1") is None


def test_build_llm_off_is_unchanged(monkeypatch):
    from agent_runtime.executor_factory import build_llm

    monkeypatch.delenv(model_proxy.PROXY_ENV, raising=False)
    monkeypatch.setenv("OPENAI_KEY", "sk-direct")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    llm = build_llm(provider="openai", model="gpt-4o-2024-11-20")
    assert llm.openai_api_key.get_secret_value() == "sk-direct"
    assert llm.openai_api_base in (None, "")
    monkeypatch.delenv("OPENAI_KEY")
    with pytest.raises(ValueError, match="needs OPENAI_KEY"):
        build_llm(provider="openai", model="gpt-4o-2024-11-20")


def test_turn_charge_off_is_the_whole_cost():
    usage = model_pricing.summarize([{"model": "gpt-4o", "input_tokens": 1000,
                                      "output_tokens": 500}])
    assert "metered" not in usage
    assert model_pricing.unmetered(usage) == {"cost_usd": usage["cost_usd"], "cost_coins": 0.0}


def test_local_value_refused_outside_local_mode(monkeypatch):
    monkeypatch.setenv(model_proxy.PROXY_ENV, "local")
    monkeypatch.setenv("AGENT_MODE", "token")
    assert model_proxy.proxy_url() is None


# --- the agent's clients through the proxy -----------------------------------------------------

def test_build_llm_on_needs_no_key_and_points_at_the_proxy(env, monkeypatch):
    from agent_runtime.executor_factory import build_llm

    for name in ("OPENAI_KEY", "LUMEN_API_KEY", "ANVILGPT_KEY"):
        monkeypatch.delenv(name)
    for provider, model in (("openai", "gpt-4o"), ("lumen", "deepseek-v4-flash"),
                            ("anvilgpt", "qwen3.8:27b")):
        llm = build_llm(provider=provider, model=model)
        assert llm.openai_api_base == f"{env}/{provider}/v1"
        assert llm.openai_api_key.get_secret_value() == model_proxy.PLACEHOLDER_KEY


def test_client_call_is_attributed_keyed_charged_and_recorded(env):
    from agent_runtime import identity, turn_control
    from agent_runtime.executor_factory import build_llm

    token = identity.set_user(identity.User(id=USER, role=10))
    try:
        handle = turn_control.begin(USER)
        with turn_control.bound(handle):
            llm = build_llm(provider="openai", model="gpt-4o")
            assert llm.invoke("hi").content == "OK"
            streamed = "".join(c.content for c in llm.stream("hi"))
    finally:
        identity.reset_user(token)
    assert streamed == "Hello"
    first, second = Fake.requests
    assert first["headers"]["authorization"] == f"Bearer {REAL_KEY}"
    for req in (first, second):
        assert model_proxy.USER_HEADER.lower() not in req["headers"]  # not forwarded upstream
    assert second["body"]["stream_options"] == {"include_usage": True}
    rows = _calls(2)
    assert [r["stream"] for r in rows] == [False, True]
    one = model_pricing.call_cost("gpt-4o", 1000, 500)
    for r in rows:
        assert r["turn"] == handle.id and r["user"] == usage_limit.owner_key(USER)
        assert r["outcome"] == "ok" and r["cost_usd"] == one and r["reasoning_tokens"] == 7
    spent = usage_limit.spent(USER)
    assert spent["usd"] == pytest.approx(2 * one) and spent["turns"] == 0


def test_refusal_reaches_the_turn_as_a_fatal_refusal(env, monkeypatch):
    from agent_runtime import identity
    from agent_runtime.executor_factory import build_llm
    from agent_runtime.llm_timeout import LLMCallTimeout

    monkeypatch.setenv("AGENT_DAILY_CREDIT_LIMIT", "0.000001")
    usage_limit.charge(USER, usd=1.0)
    token = identity.set_user(identity.User(id=USER, role=10))
    try:
        llm = build_llm(provider="openai", model="gpt-4o")
        with pytest.raises(model_proxy.ModelProxyRefusal) as err:
            llm.invoke("hi")
        with pytest.raises(model_proxy.ModelProxyRefusal):
            list(llm.stream("hi"))
    finally:
        identity.reset_user(token)
    assert isinstance(err.value, LLMCallTimeout)       # the supervisor's fatal class
    assert "usage limit" in str(err.value) and err.value.code == "daily_limit"
    assert Fake.requests == []                          # refused before the provider


def test_own_client_sends_headers_from_the_calling_thread(env, monkeypatch):
    from agent_runtime import identity
    from agent_runtime.model_client import ChatClient

    token = identity.set_user(identity.User(id=USER, role=10))
    try:
        client = ChatClient(model_proxy.route("openai"), model_proxy.PLACEHOLDER_KEY)
        client.complete({"model": "gpt-4o", "messages": [{"role": "user", "content": "x"}]})
        monkeypatch.setenv("AGENT_DAILY_CREDIT_LIMIT", "0.000001")
        with pytest.raises(model_proxy.ModelProxyRefusal):
            client.complete({"model": "gpt-4o", "messages": [{"role": "user", "content": "x"}]})
    finally:
        identity.reset_user(token)
    assert _calls()[0]["user"] == usage_limit.owner_key(USER)


def test_lumen_on_the_proxy_is_still_lumen(env):
    from agent_runtime import lumen_coins

    assert lumen_coins.is_lumen(f"{env}/lumen/v1")
    assert not lumen_coins.is_lumen(f"{env}/openai/v1")


def test_catalogue_reads_through_the_proxy(env, monkeypatch):
    from agent_runtime import executor_factory as ef

    # In-process the proxy shares this environment, so the keys stay set; what is checked is
    # that the catalogue asks the proxy (its /v1/providers) rather than reading a key itself.
    access = model_proxy.catalogue_access("openai", None, None)
    assert access["configured"] is True and access["base_url"] == f"{env}/openai/v1"
    r = httpx.get(f"{env}/lumen/v1/models", timeout=5)
    assert r.status_code == 200 and r.json()["data"][0]["id"] == "m1"
    from agent_runtime import anvil_tool_probe

    # The AnvilGPT tool probe runs in the background and would reach the fake in a later test.
    monkeypatch.setattr(anvil_tool_probe, "tool_support", lambda *a, **k: {})
    monkeypatch.setattr(ef, "_lumen_chat_model", lambda entry: True)
    lumen = [p for p in ef.list_available_models(probe_wait=0)["providers"]
             if p["provider"] == "lumen"][0]
    assert lumen["configured"] and lumen["models"] == ["m1"]


# --- the proxy's own rules ---------------------------------------------------------------------

BODY = {"model": "gpt-4o", "messages": [{"role": "user", "content": "x"}]}


def test_daily_limit_refuses_with_the_users_message(env, monkeypatch):
    monkeypatch.setenv("AGENT_DAILY_CREDIT_LIMIT", "0.000001")
    assert _post(env, "openai", BODY).status_code == 200       # under the limit: allowed
    r = _post(env, "openai", BODY)                              # now over it
    assert r.status_code == 402 and r.headers["x-should-retry"] == "false"
    err = r.json()["error"]
    assert err["type"] == model_proxy.REFUSAL_TYPE and err["code"] == "daily_limit"
    assert "resets at midnight" in err["message"]
    assert len(Fake.requests) == 1
    assert [c["outcome"] for c in _calls()] == ["ok", "refused"]


def test_anonymous_calls_are_not_limited(env, monkeypatch):
    monkeypatch.setenv("AGENT_DAILY_CREDIT_LIMIT", "0.000001")
    for _ in range(2):
        assert _post(env, "openai", BODY, user=None).status_code == 200


def test_turn_deadline(env, monkeypatch):
    from gateway.model_proxy import server

    monkeypatch.setenv("AGENT_TURN_DEADLINE_SECONDS", "60")
    assert _post(env, "openai", BODY, turn="late-turn").status_code == 200
    with server._clock._lock:
        server._clock._seen["late-turn"] -= 61
    r = _post(env, "openai", BODY, turn="late-turn")
    assert r.status_code == 403 and r.json()["error"]["code"] == "turn_deadline"
    assert _post(env, "openai", BODY, turn="another-turn").status_code == 200
    monkeypatch.setenv("AGENT_TURN_DEADLINE_SECONDS", "0")      # 0 disables
    assert _post(env, "openai", BODY, turn="late-turn").status_code == 200


def test_lumen_gate_outside_dev_and_local(env, monkeypatch):
    lumen = {**BODY, "model": "gemma-4-31b-it"}
    assert _post(env, "lumen", lumen).status_code == 200
    monkeypatch.setenv("AGENT_MODE", "token")
    r = _post(env, "lumen", lumen)
    assert r.status_code == 403 and r.json()["error"]["code"] == "model_not_allowed"
    # The operator's own Lumen default is allowed in any mode, as build_llm allows it.
    monkeypatch.setenv("AGENT_LLM_PROVIDER", "lumen")
    monkeypatch.setenv("LUMEN_MODEL", "gemma-4-31b-it")
    assert _post(env, "lumen", lumen).status_code == 200


def test_demo_pin(env, monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "demo")
    assert _post(env, "openai", {**BODY, "model": "gpt-5.6-luna"}).status_code == 200
    r = _post(env, "openai", {**BODY, "model": "gpt-5.2"})
    assert r.status_code == 403 and "demo" in r.json()["error"]["message"]
    # The process default stays callable: the agent's helpers use it whatever was picked.
    assert _post(env, "openai", {**BODY, "model": "gpt-4o-2024-11-20"}).status_code == 200


def test_demo_defaults_match_the_server():
    pytest.importorskip("flask")
    from api import server as api_server
    from gateway.model_proxy import policy

    assert (policy.DEMO_PROVIDER_DEFAULT, policy.DEMO_MODEL_DEFAULT) == \
        (api_server.DEMO_PROVIDER_DEFAULT, api_server.DEMO_MODEL_DEFAULT)


def test_reasoning_effort_as_build_llm_sends_it(env):
    _post(env, "openai", {**BODY, "model": "gpt-5.6-luna"})              # forced to none
    _post(env, "openai", {**BODY, "model": "gpt-4o", "reasoning_effort": "high"})  # dropped
    _post(env, "lumen", {**BODY, "model": "deepseek-v4-flash", "reasoning_effort": "high"})
    sent = [r["body"].get("reasoning_effort") for r in Fake.requests]
    assert sent == ["none", None, None]
    assert [c["effort"] for c in _calls()] == ["none", None, None]


def test_provider_without_a_key(env, monkeypatch):
    monkeypatch.delenv("ANVILGPT_KEY")
    r = _post(env, "anvilgpt", {**BODY, "model": "qwen3.8:27b"})
    assert r.status_code == 400 and "ANVILGPT_KEY" in r.json()["error"]["message"]


def test_unknown_provider_and_route(env):
    assert _post(env, "nope", BODY).status_code == 404
    assert httpx.get(f"{env}/openai/v1/files", timeout=5).status_code == 404
    assert httpx.get(f"{env}/openai/v1/usage", timeout=5).status_code == 404   # Lumen only


def test_shared_token(env, monkeypatch):
    monkeypatch.setenv(model_proxy.TOKEN_ENV, "s3cret")
    assert _post(env, "openai", BODY).status_code == 401
    assert _post(env, "openai", BODY,
                 headers={model_proxy.TOKEN_HEADER: "s3cret"}).status_code == 200
    assert model_proxy.attribution_headers()[model_proxy.TOKEN_HEADER] == "s3cret"


def test_provider_error_passes_through_unchanged(env, monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")       # nothing listens
    r = _post(env, "openai", BODY)
    assert r.status_code == 502 and r.json()["error"]["code"] == "upstream_unreachable"


def test_lumen_call_is_charged_in_coins(env, monkeypatch):
    from agent_runtime import lumen_coins

    monkeypatch.setattr(lumen_coins, "call_coins", lambda model, i, o: 0.5)
    _post(env, "lumen", {**BODY, "model": "deepseek-v4-flash"})
    spent = usage_limit.spent(USER)
    assert spent["coins"] == 0.5 and spent["usd"] == 0.0
    assert _calls()[0]["cost_coins"] == 0.5 and _calls()[0]["cost_usd"] is None


def test_calls_endpoint(env):
    _post(env, "openai", BODY, turn="tA")
    _post(env, "openai", BODY, turn="tB")
    rows = httpx.get(f"{env}/v1/calls", params={"turn": "tB"}, timeout=5).json()["calls"]
    assert [r["turn"] for r in rows] == ["tB"]
    rows = httpx.get(f"{env}/v1/calls", params={"user": USER}, timeout=5).json()["calls"]
    assert len(rows) == 2


# --- the turn is not charged twice -------------------------------------------------------------

def test_turn_record_leaves_out_what_the_proxy_charged(env):
    from agent_runtime import agent_chat_service, identity

    calls = [{"model": "gpt-4o", "input_tokens": 1000, "output_tokens": 500,
              "metered_by": "model_proxy"},
             {"model": "claude-x", "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.25}]
    usage = model_pricing.summarize(calls)
    assert usage["metered"]["calls"] == 1
    token = identity.set_user(identity.User(id=USER, role=10))
    try:
        agent_chat_service._charge_turn(usage)
    finally:
        identity.reset_user(token)
    spent = usage_limit.spent(USER)
    assert spent["usd"] == pytest.approx(0.25) and spent["turns"] == 1


def test_charge_counts_no_turn_and_record_counts_one(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    usage_limit.charge(USER, coins=0.1)
    usage_limit.charge(USER, usd=0.2)
    usage_limit.record(USER, {"cost_usd": 0.0, "cost_coins": 0.0})
    assert usage_limit.spent(USER) == {"credits": pytest.approx(0.3), "coins": 0.1,
                                       "usd": 0.2, "turns": 1}
    assert usage_limit.charge(None, usd=1.0) is None


def test_ledger_survives_two_writers(tmp_path, monkeypatch):
    """Two processes write the ledger with the proxy on; the file lock keeps every charge."""
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    # Threads stand in for processes: each charge takes the file lock as well as the process
    # lock, and a lost update would show as a total below 200.
    threads = [threading.Thread(target=lambda: [usage_limit.charge(USER, usd=0.01)
                                                for _ in range(50)]) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert usage_limit.spent(USER)["usd"] == pytest.approx(2.0)


def test_a_relayed_turn_is_attributed_by_the_gateway_not_the_header(env):
    """G3a: once the gateway's front has registered a turn, the agent's X-Iguide-User is not
    believed for it."""
    from gateway import turns

    turns.register("feedfacefeedface0001", type("U", (), {"id": USER})())
    _post(env, "openai", BODY, user="someone-else", turn="feedfacefeedface0001")
    _post(env, "openai", BODY, user="someone-else", turn="not-registered-turn")
    first, second = _calls(2)
    assert first["attribution"] == "gateway" and first["user"] == usage_limit.owner_key(USER)
    assert second["attribution"] == "header"
    assert second["user"] == usage_limit.owner_key("someone-else")
