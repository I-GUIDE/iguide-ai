"""Stage 380: before an update the agent takes no new question, and finishes what it has begun (``gateway/pause.py``).

On 2 October 2026 a new setting was deployed while eight turns were under way, and all eight were cut.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

pytest.importorskip("flask")
pytest.importorskip("requests")

from flask import Flask  # noqa: E402

import api.server as server  # noqa: E402
import test_gateway_turn_jobs as jobs  # noqa: E402
from agent_runtime import identity, turn_control  # noqa: E402
from api import internal_routes  # noqa: E402
from gateway import pause, turn_jobs  # noqa: E402
from test_gateway_turn_jobs import ANA, KEY, _serve, events_in, post  # noqa: E402

agent, front, store = jobs.agent, jobs.front, jobs.store       # its fixtures
SAID = {"error": "The agent is being updated. Ask again in a few minutes.", "code": "being_updated", "retryable": True}


def refused(answer) -> bool:
    return answer.status_code == 503 and answer.get_json() == SAID and int(answer.headers["Retry-After"]) > 0


def turns(client) -> dict:
    return client.get("/health").get_json()["turns"]


def until(what, seconds=10.0) -> bool:
    end = time.monotonic() + seconds
    while not what() and time.monotonic() < end:
        time.sleep(0.01)
    return what()


# --- the pause ---------------------------------------------------------------------------------

def test_a_pause_holds_until_it_is_ended_or_over(monkeypatch):
    assert not pause.on()
    pause.begin(5)
    assert pause.on()
    pause.end()
    assert not pause.on()
    pause.end()                                             # twice is once
    now = time.time()
    pause.begin(5)
    monkeypatch.setattr(pause.time, "time", lambda: now + 299)
    assert pause.on()
    monkeypatch.setattr(pause.time, "time", lambda: now + 301)
    assert not pause.on()


def test_the_server_that_starts_after_it_is_the_update_and_answers(monkeypatch):
    pause.begin(5)
    monkeypatch.setattr(pause, "_STARTED", time.time() + 1)
    assert not pause.on()
    monkeypatch.setattr(pause.time, "time", lambda: pause._STARTED + 1)
    pause.begin(5)                                          # and can be paused in its turn
    assert pause.on()


@pytest.mark.parametrize("text", ["", "{", "null", "[]", "{}", '{"began": 1}', '{"began": "x", "ends": "y"}', '"on"'])
def test_a_file_that_cannot_be_read_pauses_nothing(store, text):
    (store.parent / pause.FILE).write_text(text)
    assert not pause.on()


def test_an_operator_pauses_and_ends_it(capsys):
    pause.main(["on", "--minutes", "5"])
    assert pause.on() and "takes no new question, until " in capsys.readouterr().out
    pause.main(["off"])
    assert not pause.on() and "takes questions again" in capsys.readouterr().out


# --- the agent ---------------------------------------------------------------------------------

def test_a_paused_agent_begins_nothing_and_the_same_request_is_answered_afterwards(agent, store):
    client, turn = agent
    pause.begin(5)
    assert refused(post(client)) and refused(post(client, turnKey=KEY))
    assert refused(client.post("/agent/chat", json={"userQuery": "which counties have the most dams"}))
    assert turn.begun == 0 and not store.exists() and turns(client) == {"working": 0, "waiting": 0}
    pause.end()
    turn.says("response", None)
    assert [name for _, name in events_in(post(client, turnKey=KEY).get_data())] == ["answer", "result"]


def test_a_turn_that_has_begun_goes_on_and_its_page_may_ask_for_it_again(agent, monkeypatch):
    client, turn = agent
    turn.says("status")
    post(client, turnKey=KEY).close()                       # the connection is lost
    pause.begin(5)
    again = post(client, turnKey=KEY)
    assert again.status_code == 200
    turn.says("response", None)
    assert [name for _, name in events_in(again.get_data())] == ["status", "answer", "result"] and turn.begun == 1
    monkeypatch.setattr(server, "_require_user", lambda: ANA)
    assert refused(post(client, turnKey=KEY))               # to anybody else it is a new question


def test_what_is_wrong_with_a_question_is_said_first(agent):
    client, _ = agent
    pause.begin(5)
    assert client.post("/agent/chat", json={}).status_code == 400
    assert post(client, filePaths=["/tmp/x"]).status_code == 400


def test_a_panels_button_runs_nothing_either(monkeypatch):
    from agent_runtime import panel_run

    ran, client = [], server.app.test_client()
    monkeypatch.setattr(panel_run, "run", lambda *a, **k: ran.append(turns(client)["working"]) or {"status": "ran"})

    def press():
        return client.post("/agent/plugins/notebook/run", json={"tool": "notebook_execute", "threadId": "t1"})

    pause.begin(5)
    assert refused(press()) and not ran
    pause.end()
    assert press().get_json() == {"status": "ran"}
    assert ran == [1] and turns(client)["working"] == 0     # and an update waits for one that runs


def test_health_counts_a_turn_until_its_last_word(agent):
    client, turn = agent
    turn.says("status")
    post(client, turnKey=KEY).close()
    assert until(lambda: turns(client) == {"working": 1, "waiting": 0})
    turn.says("response")                                   # the graph has ended, and the answer is being saved
    time.sleep(0.05)
    assert turns(client)["working"] == 1
    turn.says(None)
    assert until(lambda: turns(client)["working"] == 0)
    turn.says("status")
    answer = post(client)                                   # without a key
    reader = iter(answer.response)
    next(reader)
    assert turns(client)["working"] == 1
    answer.close()                                          # and its client goes away
    assert turns(client)["working"] == 0


def test_health_counts_a_turn_that_waits_once(monkeypatch):
    monkeypatch.setattr(turn_control, "_TURNS", {})
    seen = []

    def chat(**kwargs):
        handle = turn_control.begin(None)
        handle.place = "waiting"
        seen.append(turns(client))
        handle.place = "working"
        seen.append(turns(client))
        turn_control.end(handle)
        seen.append(turns(client))
        yield {"event": "response", "data": {"answer": "hi"}}

    monkeypatch.setattr(server, "stream_agent_chat_events", chat)
    client = server.app.test_client()
    post(client).get_data()
    assert seen == [{"working": 0, "waiting": 1}, {"working": 1, "waiting": 0}, {"working": 1, "waiting": 0}]


def test_health_counts_a_turn_that_nobody_streams(monkeypatch):
    seen, client = [], server.app.test_client()

    def chat(**kwargs):
        seen.append(turns(client))
        raise RuntimeError("the model is down")

    monkeypatch.setattr(server, "run_agent_chat", chat)
    client.post("/agent/chat", json={"userQuery": "which counties have the most dams"})
    assert seen == [{"working": 1, "waiting": 0}] and turns(client)["working"] == 0


# --- behind the gateway ------------------------------------------------------------------------

@pytest.fixture
def behind(monkeypatch, agent):
    """The front over the agent's own route, whose turn the test sends."""
    from gateway.front import server as front_server

    monkeypatch.setenv(internal_routes.TOKEN_ENV, "gw")
    app = Flask("agent")
    app.register_blueprint(internal_routes.make_blueprint(server.agent_chat_stream))
    monkeypatch.setenv("AGENT_GATEWAY_AGENT_URL", _serve(app))
    return front_server.app.test_client(), agent[1]


def test_the_front_passes_the_refusal_on_and_the_question_can_be_sent_again(behind, store):
    client, turn = behind
    pause.begin(5)
    assert refused(post(client, turnKey=KEY)) and refused(post(client))
    assert turn.begun == 0 and not list(store.iterdir())
    pause.end()
    turn.says("response", None)
    assert [name for _, name in events_in(post(client, turnKey=KEY).get_data())] == ["answer", "result"]


def test_a_turn_the_front_carries_may_be_asked_for_again(behind):
    client, turn = behind
    turn.says("status")
    post(client, turnKey=KEY).close()
    pause.begin(5)
    again = post(client, turnKey=KEY)
    turn.says("response", None)
    assert [name for _, name in events_in(again.get_data())] == ["status", "answer", "result"] and turn.begun == 1


def test_the_front_counts_what_it_carries_until_the_record_is_written(front, monkeypatch):
    from gateway.front import server as front_server

    client, turn, _ = front
    writing, written = threading.Event(), threading.Event()

    def write(*args, **kwargs):
        writing.set()
        written.wait(10)

    monkeypatch.setattr(front_server, "write_record", write)
    post(client, turnKey=KEY).close()
    assert until(lambda: turns(client) == {"working": 1, "waiting": 0})
    turn.says("event: gateway_turn_record\ndata: {}\n\n".replace("{}", json.dumps({"memory_id": "m"})), None)
    assert writing.wait(10) and turns(client)["working"] == 1
    written.set()
    assert until(lambda: turns(client)["working"] == 0)
    monkeypatch.setenv("AGENT_GATEWAY_AGENT_URL", "http://127.0.0.1:9")
    assert post(client).status_code == 502 and turns(client)["working"] == 0


def test_the_agent_says_why_it_refuses_when_the_front_sent_the_history(monkeypatch):
    """It answered 500 and nothing else: the record was to be added to an answer that has none."""
    monkeypatch.setenv(internal_routes.TOKEN_ENV, "gw")
    app = Flask("agent")
    app.register_blueprint(internal_routes.make_blueprint(server.agent_chat_stream))

    def asks(**body):
        return app.test_client().post(
            "/internal/agent/chat/stream", headers={internal_routes.TOKEN_HEADER: "gw",
                                                    internal_routes.PRINCIPAL_HEADER: json.dumps({"id": "ana", "role": 4})},
            json={"userQuery": "which counties", "threadId": "t1", internal_routes.MEMORY_KEY: {"memoryId": "t1"}, **body})

    answer = asks(filePaths=["/tmp/x"])
    assert answer.status_code == 400 and "filePaths" in answer.get_json()["error"]
    pause.begin(5)
    assert refused(asks())


def test_identity_is_asked_first(agent, monkeypatch):
    """A pause is not told to someone who may not ask."""
    client, _ = agent
    pause.begin(5)
    monkeypatch.setenv("AGENT_CHAT_API_KEY", "secret")
    assert post(client).status_code == 403
    monkeypatch.setattr(server, "_require_user", lambda: (_ for _ in ()).throw(identity.TokenExpired("over")))
    assert post(client).status_code == 401
    assert turn_jobs._RUNNING == {}
