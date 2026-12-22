"""Gateway G3b: storage answered at the gateway, history pushed into the turn
(docs/agent-architecture-changes.md, Stage G3b).

With ``AGENT_GATEWAY_STORAGE`` unset, the front forwards the storage routes and the agent reads and
writes the conversation store itself, exactly as in G3a. With it set, the front answers the storage
routes with the agent's own view functions, loads the turn's history after the agent's ownership
check, and writes the turn's record that the agent hands back as the stream's last event.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

jwt = pytest.importorskip("jwt")
pytest.importorskip("flask")
pytest.importorskip("requests")

from flask import Flask, Response  # noqa: E402

import api.server as server  # noqa: E402
from agent_runtime import pushed_memory  # noqa: E402
from api import internal_routes  # noqa: E402
from gateway import request_contract  # noqa: E402
from rag_pipeline import memory_module  # noqa: E402

SECRET = "s" * 64
COOKIE = "jwt-access-token-dev"
GW_TOKEN = "gw-token-for-tests"
USER = "http://cilogon.org/serverE/users/7"
TURN = "0123456789abcdef0123456789abcdef"


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("JWT_ACCESS_TOKEN_SECRET", SECRET)
    monkeypatch.setenv("JWT_ACCESS_TOKEN_NAME", COOKIE)
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    for name in ("AGENT_MIN_ROLE", "AGENT_TOKEN_STRICT", "AGENT_MODE", "DEMO_MODE",
                 "AGENT_CHAT_API_KEY", "AGENT_CHAT_ONLY_KEYS", "AGENT_CHAT_ONLY_SOURCES",
                 internal_routes.TOKEN_ENV, "AGENT_DAILY_CREDIT_LIMIT", "AGENT_GATEWAY_STORAGE",
                 "AGENT_PERSISTENT_MEMORY"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def token():
    return jwt.encode({"id": USER, "role": 4, "exp": int(time.time()) + 3600}, SECRET,
                      algorithm="HS256")


# --- the agent's service ---------------------------------------------------------------------

@pytest.fixture
def service(monkeypatch):
    from agent_runtime import agent_chat_service as A

    def refuse(*_a, **_k):
        raise AssertionError("the agent touched the conversation store")

    for name in ("get_or_create_memory", "create_memory", "update_memory", "save_turn_trace"):
        monkeypatch.setattr(A, name, refuse)
    session = {}
    monkeypatch.setattr(A, "append_session_turn", lambda *a, **k: session.update(turn=a))
    monkeypatch.setattr(A, "append_session_files", lambda *a, **k: None)
    monkeypatch.setattr(A, "get_session_files", lambda *a, **k: [])
    monkeypatch.setattr(A, "_llm_for_request", lambda *a, **k: None)
    seen = {}

    def stream(query, **kwargs):
        seen["history"] = kwargs.get("chat_history")
        kwargs["trace_recorder"]({"event": "status", "data": {"stage": "x"}})
        yield {"event": "completed", "data": {"final_answer": "the answer", "answer": "the answer"}}

    monkeypatch.setattr(A, "stream_agent_query_events", stream)
    return A, seen, session


def test_pushed_history_is_read_and_the_writes_are_left_for_the_gateway(service):
    A, seen, session = service
    turn = pushed_memory.PushedTurn(memory_id="conv-1", history=[
        {"userQuery": "earlier question", "answer": "earlier answer", "messageId": "m0"}])
    tok = pushed_memory.push(turn)
    try:
        events = list(A.stream_agent_chat_events(user_input="now?", thread_id="t1",
                                                 memory_id="conv-1"))
    finally:
        pushed_memory.reset(tok)
    names = [e["event"] for e in events]
    # The same events the client gets when the agent writes the store itself.
    assert "memory_loaded" in names and "memory_saved" in names and "warning" not in names
    loaded = next(e for e in events if e["event"] == "memory_loaded")["data"]
    assert loaded["memory_id"] == "conv-1" and loaded["history_length"] == 1
    assert "earlier question" in json.dumps(seen["history"], default=str)
    record = turn.record()
    assert record["memory_id"] == "conv-1"
    assert record["memory"]["user_query"] == "now?" and record["memory"]["elements"] == []
    assert record["memory"]["message_id"] and isinstance(record["memory"]["answer"], str)
    assert record["trace"]["query"] == "now?" and record["trace"]["events"]
    assert session["turn"] == ("t1", "now?", "the answer")   # the agent's own copy (stage 363)


def test_a_failed_gateway_load_warns_and_falls_back_as_the_agents_own_does(service, monkeypatch):
    A, seen, _ = service
    monkeypatch.setattr(A, "build_session_memory_doc", lambda tid: {"chat_history": []})
    turn = pushed_memory.PushedTurn(memory_id=None, load_error="store unreachable")
    tok = pushed_memory.push(turn)
    try:
        events = list(A.stream_agent_chat_events(user_input="q", thread_id="t1"))
    finally:
        pushed_memory.reset(tok)
    warning = next(e for e in events if e["event"] == "warning")["data"]
    assert warning["stage"] == "memory_load" and "store unreachable" in warning["message"]
    assert turn.record() is None             # no conversation id: nothing to write, as before


def test_without_a_push_the_store_is_used_as_before(service, monkeypatch):
    A, _, _ = service
    calls = []
    monkeypatch.setattr(A, "get_or_create_memory", lambda mid: calls.append(("get", mid)) or {})
    monkeypatch.setattr(A, "update_memory", lambda mid, **k: calls.append(("update", mid)))
    monkeypatch.setattr(A, "save_turn_trace", lambda mid, **k: calls.append(("trace", mid)) or {})
    list(A.stream_agent_chat_events(user_input="q", memory_id="conv-9"))
    assert [c[0] for c in calls] == ["get", "trace", "update"]


def test_envelope_parsing():
    assert pushed_memory.from_envelope(None) is None
    t = pushed_memory.from_envelope({"memoryId": "m", "history": [{"a": 1}, "junk"]})
    assert t.memory_id == "m" and t.history == [{"a": 1}]
    for bad in ("x", {"history": "no"}):
        with pytest.raises(ValueError):
            pushed_memory.from_envelope(bad)


# --- the agent's internal route ----------------------------------------------------------------

def _internal_client(env):
    env.setenv(internal_routes.TOKEN_ENV, GW_TOKEN)
    app = Flask("t")

    def view():
        def gen():
            pushed = pushed_memory.current()     # read while the stream runs, as the service does
            yield f"event: status\ndata: {json.dumps({'pushed': bool(pushed)})}\n\n"
            if pushed is not None:
                pushed.memory = {"user_query": "q", "answer": "a"}
        return Response(gen(), mimetype="text/event-stream")

    app.register_blueprint(internal_routes.make_blueprint(view))
    return app.test_client()


def _post(client, body):
    return client.post("/internal/agent/chat/stream", json=body,
                       headers={internal_routes.TOKEN_HEADER: GW_TOKEN,
                                internal_routes.PRINCIPAL_HEADER: "null"})


def test_internal_route_pushes_history_and_appends_the_record(env):
    client = _internal_client(env)
    text = _post(client, {"userQuery": "q", "gatewayMemory": {"memoryId": "m", "history": []}}
                 ).get_data(as_text=True)
    assert '"pushed": true' in text
    last = text.strip().split("\n\n")[-1]
    assert last.startswith("event: gateway_turn_record\n")
    record = json.loads(last.split("data: ", 1)[1])
    assert record == {"memory_id": "m", "trace": None, "memory": {"user_query": "q", "answer": "a"}}
    assert pushed_memory.current() is None


def test_internal_route_without_history_is_unchanged(env):
    text = _post(_internal_client(env), {"userQuery": "q"}).get_data(as_text=True)
    assert '"pushed": false' in text and "gateway_turn_record" not in text


def test_internal_route_refuses_unreadable_history(env):
    assert _post(_internal_client(env), {"gatewayMemory": "nope"}).status_code == 400


def test_only_the_internal_route_reads_the_history_key():
    source = (Path(server.__file__)).read_text(encoding="utf-8")
    assert internal_routes.MEMORY_KEY not in source


# --- the front -----------------------------------------------------------------------------------

class _FakeAgent:
    def __init__(self, record=None, split=False, always=False):
        self.calls = []
        self.app = Flask("fake-agent")
        self.record = record

        @self.app.route("/internal/agent/chat/stream", methods=["POST"])
        def internal():
            from flask import request
            body = request.get_json()
            self.calls.append({"body": body})

            def gen():
                yield 'event: turn\ndata: {"turn_id": "%s"}\n\n' % TURN
                yield 'event: result\ndata: {"answer": "hi"}\n\n'
                if self.record is not None and (always or body.get("gatewayMemory")):
                    block = ("event: gateway_turn_record\ndata: "
                             + json.dumps(self.record) + "\n\n")
                    if split:                       # the marker split across two writes
                        yield block[:9]
                        time.sleep(0.05)
                        yield block[9:]
                    else:
                        yield block
            return Response(gen(), mimetype="text/event-stream")

        @self.app.route("/agent/<path:rest>", methods=["GET", "POST", "PUT", "DELETE"])
        def anything(rest):
            self.calls.append({"path": rest})
            return {"from": "agent"}, 200


def _serve(app) -> str:
    from werkzeug.serving import make_server

    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_port}"


@pytest.fixture
def store(monkeypatch):
    """The conversation store, in memory: what the front loads and what it writes."""
    docs = {"conv-1": {"owner_id": USER, "chat_history": [
        {"userQuery": "before", "answer": "earlier", "messageId": "m0"}]}}
    writes = []

    def owner_check(normalized):
        mid = normalized.get("memory_id") or normalized.get("thread_id")
        doc = docs.get(mid)
        if doc is not None and doc.get("owner_id") != USER:
            raise memory_module.MemoryAccessDenied(mid)

    monkeypatch.setattr(request_contract, "_assert_chat_memory_owner", owner_check)
    monkeypatch.setattr(memory_module, "get_or_create_memory",
                        lambda mid: docs.setdefault(mid, {"chat_history": []}))
    monkeypatch.setattr(memory_module, "create_memory",
                        lambda name, owner_id=None: docs.setdefault("new-1", {"chat_history": []})
                        and "new-1")
    monkeypatch.setattr(memory_module, "update_memory",
                        lambda mid, **k: writes.append(("memory", mid, k)))
    monkeypatch.setattr(memory_module, "save_turn_trace",
                        lambda mid, **k: writes.append(("trace", mid, k)) or {"stored": True})
    return docs, writes


RECORD = {"memory_id": "conv-1",
          "trace": {"thread_id": "t", "query": "q", "events": [{"e": 1}], "answer": "hi",
                    "model": None, "provider": None, "usage": None},
          "memory": {"user_query": "q", "message_id": "m1", "answer": "hi", "elements": [],
                     "usage": None}}


def _front(env, fake):
    from gateway.front import server as front_server

    env.setenv("AGENT_GATEWAY_AGENT_URL", _serve(fake.app))
    env.setenv(internal_routes.TOKEN_ENV, GW_TOKEN)
    env.setenv("AGENT_MODE", "token")
    client = front_server.app.test_client()
    client.set_cookie(COOKIE, token())
    return client


def test_storage_is_off_by_default_and_history_is_not_pushed(env, store):
    from gateway.front import server as front_server

    fake = _FakeAgent(record=RECORD)
    client = _front(env, fake)
    assert not front_server.storage_enabled()
    text = client.post("/agent/chat/stream",
                       json={"userQuery": "q", "memoryId": "conv-1",
                             "gatewayMemory": {"memoryId": "conv-1", "history": [
                                 {"userQuery": "planted", "answer": "by the client"}]}}
                       ).get_data(as_text=True)
    assert "gatewayMemory" not in fake.calls[-1]["body"]   # a client's own copy never passes
    assert "gateway_turn_record" not in text and store[1] == []
    assert client.get("/agent/conversations").get_json() == {"from": "agent"}


def test_front_pushes_history_strips_the_record_and_writes_it(env, store):
    docs, writes = store
    env.setenv("AGENT_GATEWAY_STORAGE", "1")
    fake = _FakeAgent(record=RECORD, split=True)
    client = _front(env, fake)
    text = client.post("/agent/chat/stream",
                       json={"userQuery": "q", "memoryId": "conv-1",
                             "gatewayMemory": {"memoryId": "conv-1", "history": [
                                 {"userQuery": "planted", "answer": "by the client"}]}}
                       ).get_data(as_text=True)
    pushed = fake.calls[-1]["body"]["gatewayMemory"]
    assert pushed["memoryId"] == "conv-1" and pushed["checked"] == "conv-1"
    assert [h["userQuery"] for h in pushed["history"]] == ["before"]   # the store's, not the client's
    assert "gateway_turn_record" not in text and text.endswith('{"answer": "hi"}\n\n')
    assert [w[0] for w in writes] == ["trace", "memory"]
    assert writes[1][1] == "conv-1" and writes[1][2]["message_id"] == "m1"


def test_a_record_is_written_only_to_the_conversation_the_front_loaded(env, store):
    """Stage 341. The caller's ownership is asserted for the conversation the front loads, so that
    one is where the turn goes, whatever id the agent's record carries. A turn the front loaded no
    conversation for writes none."""
    docs, writes = store
    docs["theirs"] = {"owner_id": "someone-else", "chat_history": []}
    env.setenv("AGENT_GATEWAY_STORAGE", "1")
    client = _front(env, _FakeAgent(record={**RECORD, "memory_id": "theirs"}, always=True))
    client.post("/agent/chat/stream", json={"userQuery": "q", "memoryId": "conv-1"}).get_data()
    assert [(w[0], w[1]) for w in writes] == [("trace", "conv-1"), ("memory", "conv-1")]
    text = client.post("/agent/chat/stream", json={"userQuery": "q", "memoryId": "conv-1",
                                                   "usePersistentMemory": False}
                       ).get_data(as_text=True)
    assert len(writes) == 2 and "gateway_turn_record" not in text


def test_front_creates_the_conversation_a_first_turn_names_none_of(env, store):
    env.setenv("AGENT_GATEWAY_STORAGE", "1")
    fake = _FakeAgent()
    _front(env, fake).post("/agent/chat/stream", json={"userQuery": "q"}).get_data()
    assert fake.calls[-1]["body"]["gatewayMemory"] == {
        "memoryId": "new-1", "history": [], "checked": None}
    assert "memoryId" not in fake.calls[-1]["body"]     # the thread id derivation is untouched


def test_front_refuses_another_users_conversation_with_the_agents_frame(env, store):
    docs, _ = store
    docs["theirs"] = {"owner_id": "someone-else", "chat_history": [{"userQuery": "secret"}]}
    env.setenv("AGENT_GATEWAY_STORAGE", "1")
    fake = _FakeAgent()
    text = _front(env, fake).post("/agent/chat/stream",
                                  json={"userQuery": "q", "threadId": "theirs"}
                                  ).get_data(as_text=True)
    assert text.startswith("event: error") and "not_your_conversation" in text
    assert fake.calls == []


def test_front_reports_a_failed_write_as_the_agent_would(env, store, monkeypatch):
    env.setenv("AGENT_GATEWAY_STORAGE", "1")

    def down(mid, **k):
        raise RuntimeError("cluster red")

    monkeypatch.setattr(memory_module, "update_memory", down)
    text = _front(env, _FakeAgent(record=RECORD)).post(
        "/agent/chat/stream", json={"userQuery": "q", "memoryId": "conv-1"}).get_data(as_text=True)
    last = text.strip().split("\n\n")[-1]
    assert last.startswith("event: status") and "persistent_memory_update_failed" in last
    assert "cluster red" in last


def test_front_answers_storage_routes_itself_when_on(env, tmp_path):
    from gateway.front import server as front_server

    env.setenv("AGENT_GATEWAY_STORAGE", "1")
    fake = _FakeAgent()
    client = _front(env, fake)
    import io
    r = client.post("/agent/files/upload?threadId=t1",
                    data={"files": (io.BytesIO(b"a,b\n1,2\n"), "pts.csv")},
                    content_type="multipart/form-data")
    assert r.status_code == 200, r.get_data(as_text=True)
    file_id = r.get_json()["files"][0]["file_id"]
    d = client.get(f"/agent/files/{file_id}/download")
    assert d.status_code == 200 and d.get_data() == b"a,b\n1,2\n"
    assert fake.calls == []                              # the agent saw neither
    # Every storage rule the agent has, the front has: taken from its URL map, not a list.
    want = {r.rule for r in server.app.url_map.iter_rules()
            if r.rule.startswith(front_server.STORAGE_PREFIXES)}
    have = {r.rule for r in front_server.app.url_map.iter_rules()
            if r.endpoint.startswith("storage:")}
    assert want and want == have
