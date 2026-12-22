"""Editing an earlier message while the gateway holds the conversation (architecture stage 340).

Under test, end to end: the agent's own turn route and chat service behind the gateway's front, over
HTTP. Only the model's run and the search cluster are stand-ins, so the store's own functions read
and cut the conversation. The agent decides whether the edit can be made and cuts what it keeps; the
gateway then cuts the stored conversation, before the client sees any of the turn. A refused edit
cuts nothing in either place, an edit the user walks away from is cut in both, and a cut the store
refuses is tried again with the turn's record. The agent never opens the store.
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
requests = pytest.importorskip("requests")

from flask import Flask  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402

import agent_runtime.agent_chat_service as acs  # noqa: E402
import api.server as server  # noqa: E402
from agent_runtime import (code_loop, conversation_log, pushed_memory, rewind,  # noqa: E402
                           session_memory as sm, single_loop)
from api import internal_routes  # noqa: E402
from gateway.front import server as front  # noqa: E402
from rag_pipeline import memory_module  # noqa: E402

SECRET = "s" * 64
COOKIE = "jwt-access-token-dev"
USER = "http://cilogon.org/serverE/users/7"


class Cluster:
    """The search cluster under ``memory_module``'s own functions."""

    def __init__(self):
        self.docs = {}
        self.refuse_updates = 0
        self.by_agent = []

    def _call(self, what):
        if pushed_memory.current() is not None:      # set only while the agent runs the turn
            self.by_agent.append(what)

    def get(self, index, id):
        self._call(("get", index))
        if (index, id) not in self.docs:
            raise memory_module.NotFoundError(404, "not_found", {})
        return {"_source": json.loads(json.dumps(self.docs[(index, id)]))}

    def index(self, index, id, body, **_kw):
        self._call(("index", index))
        self.docs[(index, id)] = json.loads(json.dumps(body, default=str))

    def update(self, index, id, body, **_kw):
        self._call(("update", index))
        if self.refuse_updates:
            self.refuse_updates -= 1
            raise RuntimeError("cluster red")
        self.docs[(index, id)].update(json.loads(json.dumps(body["doc"], default=str)))

    def questions(self, memory_id="conv"):
        doc = self.docs[(memory_module.MEMORY_INDEX, memory_id)]
        return [t["userQuery"] for t in doc["chat_history"]]


def _serve(app) -> str:
    from werkzeug.serving import make_server

    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_port}"


class Stack:
    """The front and the agent, with what each turn's model was given."""

    def __init__(self, env):
        self.cluster = Cluster()
        self.seen = []
        self.hold = None                # an Event: the turn waits on it after its first event
        env.setattr(memory_module, "_get_opensearch_client", lambda: self.cluster)
        env.setattr(acs, "stream_agent_query_events", self._run)
        env.setattr(acs, "_llm_for_request", lambda *a, **k: None)
        agent = Flask("agent")
        agent.register_blueprint(internal_routes.make_blueprint(server.agent_chat_stream))
        env.setenv("AGENT_GATEWAY_AGENT_URL", _serve(agent))
        self.url = _serve(front.app) + "/agent/chat/stream"
        self.client = requests.Session()
        self.client.trust_env = False
        self.client.cookies.set(COOKIE, jwt.encode(
            {"id": USER, "role": 4, "exp": int(time.time()) + 3600}, SECRET, algorithm="HS256"))

    def _run(self, query, *, chat_history=None, thread_id=None, trace_recorder=None, **_kw):
        self.seen.append([m["content"] for m in chat_history or [] if m["role"] == "user"])
        n = len(self.seen)
        key = f"{thread_id}::single"
        code_loop.THREADS.put(key, [*code_loop.THREADS.get(key),
                                    HumanMessage(content=query, id=f"h{n}"),
                                    AIMessage(content=f"answer {n}", id=f"a{n}")])
        trace_recorder({"event": "status", "data": {"stage": "x"}})
        yield {"event": "status", "data": {"stage": "started"}}
        while self.hold is not None and not self.hold.wait(0.05):
            yield {"event": "keepalive", "data": {}}
        yield {"event": "completed", "data": {"final_answer": f"answer {n}", "thread_id": thread_id,
                                               "available_skills": [], "route_trace": {}}}

    def post(self, text, rewind_to=None):
        body = {"userQuery": text, "threadId": "conv"}
        if self.seen:
            body["memoryId"] = "conv"           # the page learns it from the first turn
        if rewind_to is not None:
            body["rewindTo"] = rewind_to
        return self.client.post(self.url, json=body, stream=True, timeout=30)

    def settle(self):
        """Wait for an abandoned turn to notice that nobody reads it."""
        until = time.time() + 10
        while rewind._RUNNING and time.time() < until:
            time.sleep(0.02)
        self.hold = None

    def turn(self, text, rewind_to=None):
        out = self.post(text, rewind_to).text
        assert "gateway_turn" not in out, "what passes between the two never reaches the client"
        return out


@pytest.fixture(params=["memory", "log"])
def stack(request, monkeypatch, tmp_path):
    """Run on the agent's process memory, and on its conversation log as the deployment has it."""
    for name in ("AGENT_MIN_ROLE", "AGENT_TOKEN_STRICT", "DEMO_MODE", "AGENT_CHAT_API_KEY",
                 "AGENT_CHAT_ONLY_KEYS", "AGENT_CHAT_ONLY_SOURCES", "AGENT_DAILY_CREDIT_LIMIT",
                 "AGENT_PERSISTENT_MEMORY", "AGENT_GATEWAY_CHECKS", single_loop.ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JWT_ACCESS_TOKEN_SECRET", SECRET)
    monkeypatch.setenv("JWT_ACCESS_TOKEN_NAME", COOKIE)
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.setenv(internal_routes.TOKEN_ENV, "gw-token-for-tests")
    monkeypatch.setenv("AGENT_GATEWAY_STORAGE", "1")
    monkeypatch.setenv(conversation_log.ENV, "1" if request.param == "log" else "0")

    def forget():
        sm.reset_all()
        code_loop.THREADS.clear()
        code_loop.COMPACTIONS.clear()
        conversation_log.forget_cache()

    forget()
    made = Stack(monkeypatch)
    for text in ("one", "two", "three"):
        made.turn(text)
    assert made.cluster.questions() == ["one", "two", "three"]
    yield made
    made.settle()
    assert made.cluster.by_agent == [], "the agent opened the store the gateway holds"
    forget()


def test_an_edit_is_made_in_the_store_and_in_the_agent(stack):
    out = stack.turn("two, edited", rewind_to=1)
    assert "answer 4" in out
    assert stack.seen[-1] == ["one"], "the edited turn does not read the turns it replaces"
    assert stack.cluster.questions() == ["one", "two, edited"]
    # And the conversation goes on from there, the next edit included.
    stack.turn("four")
    assert stack.seen[-1] == ["one", "two, edited"]
    stack.turn("four, edited", rewind_to=2)
    assert stack.seen[-1] == ["one", "two, edited"]
    assert stack.cluster.questions() == ["one", "two, edited", "four, edited"]


def test_a_refused_edit_cuts_nothing(stack):
    out = stack.turn("edit", rewind_to=7)
    error = json.loads(out.split("event: error\ndata: ", 1)[1].split("\n\n")[0])
    assert (error["reason"], error["detail"]) == ("rewind_refused", "not_recorded")
    assert len(stack.seen) == 3, "the edited turn did not run"
    assert stack.cluster.questions() == ["one", "two", "three"]
    stack.turn("four")
    assert stack.seen[-1] == ["one", "two", "three"]


def test_an_edit_the_user_walks_away_from_is_cut_in_both_places(stack):
    stack.hold = threading.Event()
    response = stack.post("two, edited", rewind_to=1)
    first = next(response.iter_content(chunk_size=None))
    assert b"gateway_turn" not in first and b"Agent chat started" in first
    assert stack.cluster.questions() == ["one"], "cut before the client saw any of the turn"
    response.close()                            # no record will come
    stack.settle()
    stack.turn("again")
    assert stack.seen[-1] == ["one"]
    assert stack.cluster.questions() == ["one", "again"]


def test_a_cut_the_store_refused_is_made_with_the_turns_record(stack):
    stack.cluster.refuse_updates = 1
    out = stack.turn("two, edited", rewind_to=1)
    assert "persistent_memory_update_failed" not in out
    assert stack.cluster.questions() == ["one", "two, edited"]


def test_a_store_that_stays_down_never_gets_the_edit_after_the_turns_it_replaces(stack):
    stack.cluster.refuse_updates = 99
    out = stack.turn("two, edited", rewind_to=1)
    assert "persistent_memory_update_failed: cluster red" in out
    assert stack.cluster.questions() == ["one", "two", "three"]


def test_the_agents_word_alone_cuts_nothing(stack, monkeypatch):
    """On a turn whose request asked for no edit, the event is not the gateway's to act on."""
    real = pushed_memory.from_envelope

    def says_it_rewound(value):
        turn = real(value)
        turn.rewound = True
        return turn

    monkeypatch.setattr(pushed_memory, "from_envelope", says_it_rewound)
    out = stack.post("four").text
    assert "gateway_turn_rewound" in out and "answer 4" in out
    assert stack.cluster.questions() == ["one", "two", "three", "four"]


EVENT = b"event: gateway_turn_rewound\ndata: {}\n\n"
REST = b"event: turn\ndata: {}\n\nevent: result\ndata: {}\n\n"


@pytest.mark.parametrize("stream, cuts", [(EVENT + REST, 1), (REST, 0), (EVENT, 1), (b"", 0),
                                          (EVENT[:20], 0)])
def test_the_event_is_found_however_the_stream_is_split(stream, cuts):
    splits = [[stream[:i], stream[i:]] for i in range(len(stream) + 1)]
    splits.append([stream[i:i + 1] for i in range(len(stream))])
    for chunks in splits:
        done = []
        out = b"".join(front._after_rewound(iter(chunks), lambda: done.append(1)))
        assert (out, len(done)) == (stream[len(EVENT):] if cuts else stream, cuts), chunks
