"""Stage 361: a turn is a job that its page can leave and come back to (``gateway/turn_jobs.py``).

The tab was closed, and the turn was lost. A request that names a ``turnKey`` runs to its end now, whoever
reads it, and its events can be read again from any point, on the agent and at the gateway's front.
"""
from __future__ import annotations

import json
import os
import queue
import re
import sys
import threading
import time
from itertools import chain
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

pytest.importorskip("flask")
requests = pytest.importorskip("requests")

from flask import Flask, Response, request  # noqa: E402

import api.server as server  # noqa: E402
from agent_runtime import identity, turn_control  # noqa: E402
from api import internal_routes  # noqa: E402
from gateway import turn_jobs  # noqa: E402

fcntl = pytest.importorskip("fcntl")

KEY, TURN_ID, END = "0123456789abcdef-turn", "0123456789abcdef", b": end\n\n"
ANA, BEN = identity.User(id="ana", role=4), identity.User(id="ben", role=4)


@pytest.fixture(autouse=True)
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    for name in ("AGENT_CHAT_API_KEY", "AGENT_MODE", "AGENT_TOKEN_STRICT", internal_routes.TOKEN_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(turn_jobs, "_last_prune", 0.0)
    yield tmp_path / "turn_streams"
    for job in list(turn_jobs._RUNNING.values()):       # a test that failed half way
        job.drop()


class Turn:
    """A turn whose events the test sends, one at a time."""

    def __init__(self):
        self.said, self.begun, self.ended = queue.Queue(), 0, threading.Event()

    def __call__(self):
        self.begun += 1
        try:
            while (item := self.said.get(timeout=20)) is not None:
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            self.ended.set()

    def says(self, *items):
        for item in items:
            self.said.put(event(item) if isinstance(item, str) and not item.startswith((":", "event")) else item)


def event(name, **data):
    return f"event: {name}\ndata: {json.dumps(data)}\n\n"


def events_in(raw):
    """``[(number, name)]`` of an answer's events."""
    out = []
    for block in raw.decode().split("\n\n"):
        lines = dict(ln.split(": ", 1) for ln in block.splitlines() if ln and not ln.startswith(":"))
        if lines:
            out.append((int(lines["id"]) if "id" in lines else None, lines["event"]))
    return out


def read(after=0, user=None, key=KEY):
    return b"".join(turn_jobs.reading(key, user, after).response)


@pytest.fixture
def app():
    with server.app.test_request_context():
        yield


# --- the log ----------------------------------------------------------------------------------

def test_a_turn_goes_on_when_its_reader_leaves_and_is_read_from_any_point(app):
    turn = Turn()
    answer = turn_jobs.respond({"turnKey": KEY}, None, turn)
    turn.says("one")
    reader = iter(answer.response)
    assert events_in(next(reader)) == [(1, "one")]
    reader.close()                                          # the tab is closed
    turn.says("two", "three", None)
    assert turn.ended.wait(10)
    raw = read()
    assert events_in(raw) == [(1, "one"), (2, "two"), (3, "three")] and raw.endswith(END)
    assert events_in(read(after=1)) == [(2, "two"), (3, "three")]
    assert read(after=3) == END                             # there is no more, and it says so
    assert turn_jobs.state(KEY) == "ended"


def test_a_turn_has_ended_for_its_reader_once_its_end_is_written(app, monkeypatch):
    """Its thread lets go of the log a moment later. On a busy machine a page that asked in between was told
    that the turn is running."""
    class Running(dict):
        def pop(self, *key):                                # its thread begins to let go
            asked.append(turn_jobs.state(KEY))
            return super().pop(*key)

    monkeypatch.setattr(turn_jobs, "_RUNNING", Running())
    asked, turn = [], Turn()
    answer = turn_jobs.respond({"turnKey": KEY}, None, turn)
    turn.says("one", None)
    b"".join(answer.response)
    assert turn.ended.wait(10)
    for _ in range(100):
        if asked:
            break
        time.sleep(0.02)
    assert asked == ["ended"]


def test_a_reader_follows_a_turn_that_is_still_running(app):
    turn, got = Turn(), []
    turn_jobs.respond({"turnKey": KEY}, None, turn)
    turn.says("one")
    reader = threading.Thread(target=lambda: got.extend(events_in(read())))
    reader.start()
    assert turn_jobs.state(KEY) == "running"
    turn.says("two", None)
    reader.join(10)
    assert got == [(1, "one"), (2, "two")]


def test_the_same_request_sent_twice_is_one_turn(app):
    turn = Turn()
    first = turn_jobs.respond({"turnKey": KEY}, None, turn)
    second = turn_jobs.respond({"turn_key": KEY}, None, turn)
    turn.says("one", None)
    assert events_in(b"".join(first.response)) == events_in(b"".join(second.response)) == [(1, "one")]
    assert turn.begun == 1


def test_a_request_without_a_key_is_not_a_job_and_an_unusable_key_is_said(app, store):
    assert turn_jobs.respond({"userQuery": "hi"}, None, Turn()) is None
    for bad in ("short", "../../0123456789abcdef", "a" * 65, 17, ["x"]):
        with pytest.raises(ValueError, match="turnKey"):
            turn_jobs.respond({"turnKey": bad}, None, Turn())
    assert not store.exists()


def test_a_turn_is_its_users_alone(app, store):
    turn = Turn()
    turn_jobs.respond({"turnKey": KEY}, ANA, turn)
    turn.says("one", None)
    assert events_in(read(user=ANA)) == [(1, "one")]
    for user in (BEN, None):
        assert turn_jobs.reading(KEY, user)[1] == 404
        assert turn_jobs.respond({"turnKey": KEY}, user, turn)[1] == 404      # nor can a key be taken over
    assert turn_jobs.reading("no-such-turn-was-begun", ANA)[1] == 404
    outside = store.parent / "a-file-of-something-else.sse"
    outside.write_bytes(b': {"owner": "ana"}\n\n' + END)
    assert turn_jobs.reading(f"../{outside.stem}", ANA)[1] == 404
    assert turn.begun == 1


def test_a_turn_that_a_restart_cut_says_so(app, store):
    store.mkdir()
    (store / f"{KEY}.sse").write_text(': {"owner": null, "thread": "t"}\n\n'
                                      "id: 1\nevent: turn\ndata: {}\n\nid: 2\nevent: stat")
    raw = read()
    assert events_in(raw) == [(1, "turn"), (None, "error")] and raw.endswith(END)
    assert b"turn_cut" in raw and b"server restarted" in raw
    assert events_in(read(after=1)) == [(None, "error")]
    assert turn_jobs.state(KEY) == "cut"


def test_another_process_can_tell_that_a_turn_runs(app, monkeypatch):
    turn = Turn()
    turn_jobs.respond({"turnKey": KEY}, None, turn)
    with monkeypatch.context() as elsewhere:
        elsewhere.setattr(turn_jobs, "_RUNNING", {})
        assert turn_jobs.state(KEY) == "running"
    turn.says(None)
    assert turn.ended.wait(10)


def test_a_turn_that_another_process_runs_is_followed(app, store, monkeypatch):
    monkeypatch.setattr(turn_jobs, "POLL_S", 0.01)
    store.mkdir()
    with open(store / f"{KEY}.sse", "wb", buffering=0) as log:
        fcntl.flock(log, fcntl.LOCK_EX)                     # what the process that runs it holds
        log.write(b': {"owner": null}\n\nid: 1\nevent: one\ndata: {}\n\n')
        assert turn_jobs.state(KEY) == "running"
        reader = iter(turn_jobs.reading(KEY, None).response)
        assert events_in(next(reader)) == [(1, "one")]
        threading.Timer(0.1, log.write, [b"id: 2\nevent: two\ndata: {}\n\n: end\n\n"]).start()
        assert events_in(b"".join(reader)) == [(2, "two")]


def test_a_turn_that_fails_ends_with_an_error(app):
    turn = Turn()
    turn_jobs.respond({"turnKey": KEY}, None, turn)
    turn.says("one", OSError("the agent went away"))
    raw = read()
    assert events_in(raw) == [(1, "one"), (2, "error")] and b"connection to the agent was lost" in raw
    assert b"went away" not in raw                          # that is for the server's log
    assert turn_jobs.state(KEY) == "ended"


def test_a_quiet_turn_keeps_its_readers_connection(app, monkeypatch):
    monkeypatch.setattr(turn_jobs, "KEEPALIVE_S", 0.05)
    turn = Turn()
    reader = iter(turn_jobs.respond({"turnKey": KEY}, None, turn).response)
    assert next(reader) == next(reader) == b": keepalive\n\n"
    turn.says(": keepalive\n\n", "one", None)               # the turn's own are not kept
    assert events_in(b"".join(reader)) == [(1, "one")]
    assert b"keepalive" not in turn_jobs._path(KEY).read_bytes()


def test_events_that_arrive_in_pieces_are_numbered_as_events(app):
    turn = Turn()
    turn_jobs.respond({"turnKey": KEY}, None, turn)
    whole = (event("one", text="a" * 50) + ": keepalive\n\n" + event("two") + event("three")).encode()
    turn.says(*(whole[i:i + 7] for i in range(0, len(whole), 7)), None)
    assert events_in(read()) == [(1, "one"), (2, "two"), (3, "three")]


def test_one_reader_too_many_gets_what_is_there_and_comes_back(app, monkeypatch):
    monkeypatch.setattr(turn_jobs, "_READERS", threading.BoundedSemaphore(1))
    turn = Turn()
    first = iter(turn_jobs.respond({"turnKey": KEY}, None, turn).response)
    turn.says("one")
    assert events_in(next(first)) == [(1, "one")]           # it waits for the next
    raw = read()
    assert events_in(raw) == [(1, "one")] and END not in raw    # this one does not, and is not told of an end
    first.close()
    turn.says("two", None)
    assert events_in(read()) == [(1, "one"), (2, "two")]


def test_the_servers_have_a_thread_left_when_every_place_is_taken():
    """A response that reads a turn holds one of its server's threads. With every place taken there is still one
    for ``/health``, or the watchdog restarts a server that is only busy, and its turns are lost."""
    root = Path(__file__).resolve().parents[2]
    places = 8 + turn_control.MAX_WAITING               # AGENT_MAX_TURNS' default
    assert places <= turn_jobs.MAX_READERS
    for file, before in (("rag_pipeline/Dockerfile", "0.0.0.0:5002"), ("docker-compose.yml", "0.0.0.0:5080")):
        threads = re.search(re.escape(before) + r'", "--threads", "(\d+)"', (root / file).read_text(encoding="utf-8"))
        assert int(threads.group(1)) > turn_jobs.MAX_READERS, file


def test_a_key_is_free_again_when_its_turn_did_not_begin(app, store):
    job = turn_jobs.claim(KEY, None, {})
    assert turn_jobs.claim(KEY, None, {}) is None
    job.drop()
    assert not list(store.iterdir()) and KEY not in turn_jobs._RUNNING
    turn = Turn()
    turn_jobs.claim(KEY, None, {}).run(turn)
    turn.says("one", None)
    assert events_in(read()) == [(1, "one")]


def test_a_conversations_turns_go_with_it_and_old_ones_go_by_themselves(app, store, monkeypatch):
    def ended(key, user, thread):
        turn_jobs.claim(key, user, {"threadId": thread})._close(b": end\n\n")

    ended(KEY, ANA, "t1"), ended(KEY + "2", ANA, "t2"), ended(KEY + "3", BEN, "t1")
    turn_jobs.forget(ANA, "t1")
    assert sorted(p.stem for p in store.iterdir()) == [KEY + "2", KEY + "3"]
    os.utime(store / f"{KEY}2.sse", (time.time() - turn_jobs.KEEP_S - 60,) * 2)
    monkeypatch.setattr(turn_jobs, "_last_prune", 0.0)
    ended(KEY, ANA, "t1")
    assert sorted(p.stem for p in store.iterdir()) == [KEY, KEY + "3"]


# --- the agent --------------------------------------------------------------------------------

@pytest.fixture
def agent(monkeypatch):
    """The agent's own route, over a turn whose events the test sends."""
    turn = Turn()

    def chat(**kwargs):
        for item in turn():
            yield {"event": item.split()[1], "data": {"answer": "hi", "stage": "s", "thread_id": kwargs["thread_id"]}}

    monkeypatch.setattr(server, "stream_agent_chat_events", chat)
    return server.app.test_client(), turn


def post(client, **body):
    return client.post("/agent/chat/stream", json={"userQuery": "hi", "threadId": "t1", **body})


def test_the_agent_finishes_a_turn_whose_page_was_closed(agent):
    client, turn = agent
    turn.says("status")
    answer = post(client, turnKey=KEY)
    assert answer.status_code == 200 and answer.mimetype == "text/event-stream"
    answer.close()
    assert client.get(f"/agent/chat/turns?keys={KEY},unknown-key-0123456").get_json() == {"turns": {KEY: "running"}}
    turn.says("response", None)
    raw = client.get(f"/agent/chat/turns/{KEY}/events").get_data()
    assert [name for _, name in events_in(raw)] == ["status", "answer", "result"]
    raw = client.get(f"/agent/chat/turns/{KEY}/events?after=2").get_data()
    assert events_in(raw) == [(3, "result")]
    assert client.get(f"/agent/chat/turns?keys={KEY}").get_json() == {"turns": {KEY: "ended"}}


def test_without_a_key_the_agent_streams_as_before(agent, store):
    client, turn = agent
    turn.says("response", None)
    raw = post(client).get_data()
    assert events_in(raw) == [(None, "answer"), (None, "result")]
    assert not store.exists()


def test_the_agent_refuses_an_unusable_key(agent):
    client, turn = agent
    refused = post(client, turnKey="short")
    assert refused.status_code == 400 and "turnKey" in refused.get_json()["error"]


def test_the_routes_ask_who_is_calling_as_the_chat_does(agent, monkeypatch):
    client, turn = agent
    turn.says(None)
    post(client, turnKey=KEY).get_data()
    monkeypatch.setenv("AGENT_CHAT_API_KEY", "secret")
    for url in (f"/agent/chat/turns/{KEY}/events", f"/agent/chat/turns?keys={KEY}"):
        assert client.get(url).status_code == 403
        assert client.get(url, headers={"X-API-KEY": "secret"}).status_code == 200


def test_a_turn_that_waits_says_so_on_the_page(monkeypatch):
    """The page draws a status that has a ``message``, and no other: the rest are the graph's own steps."""
    monkeypatch.setattr(server, "stream_agent_chat_events", lambda **kwargs: iter([
        {"event": "status", "data": {"status": "Waiting for a free place", "message": "Waiting for a free place"}},
        {"event": "status", "data": {"stage": "started"}}]))
    body = server.app.test_client().post("/agent/chat/stream", json={"userQuery": "hi"}).get_data(as_text=True)
    assert 'data: {"status": "Waiting for a free place", "message": "Waiting for a free place"}' in body
    assert 'data: {"status": "Started"}' in body


def test_the_busy_agent_says_so_and_health_counts_the_turns(monkeypatch):
    said = server._classify_stream_error(turn_control.TooManyTurns("The agent is busy: try again."))
    assert said == {"code": "busy", "retryable": True, "error": "The agent is busy: try again."}
    monkeypatch.setattr(turn_control, "_TURNS", {})
    with turn_control.in_place(None):
        health = server.app.test_client().get("/health").get_json()
    assert health["status"] == "healthy" and health["turns"] == {"working": 1, "waiting": 0}


# --- the gateway's front ----------------------------------------------------------------------

def _serve(app) -> str:
    from werkzeug.serving import make_server

    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_port}"


@pytest.fixture
def front(monkeypatch):
    """The front, over an agent whose turn the test sends."""
    from gateway.front import server as front_server

    fake, turn, bodies = Flask("agent"), Turn(), []

    @fake.route("/internal/agent/chat/stream", methods=["POST"])
    def internal():
        bodies.append(request.get_json())
        if bodies[-1]["userQuery"] == "refuse":
            return {"error": "no"}, 400
        return Response(chain([event("turn", turn_id=TURN_ID)], turn()), mimetype="text/event-stream")

    monkeypatch.setenv("AGENT_GATEWAY_AGENT_URL", _serve(fake))
    monkeypatch.setenv(internal_routes.TOKEN_ENV, "gw")
    return front_server.app.test_client(), turn, bodies


def test_the_front_carries_a_turn_whose_page_was_closed(front):
    client, turn, bodies = front
    post(client, turnKey=KEY).close()
    turn.says("answer", None)
    raw = client.get(f"/agent/chat/turns/{KEY}/events").get_data()
    assert events_in(raw) == [(1, "turn"), (2, "answer")]
    assert len(bodies) == 1 and "turnKey" not in bodies[0]      # the job is the front's
    assert client.get(f"/agent/chat/turns?keys={KEY}").get_json() == {"turns": {KEY: "ended"}}
    from gateway import turns
    assert turns.lookup(TURN_ID) == {"user": None}              # and the turn is still attributed


def test_the_platforms_pages_may_come_back_for_a_turn(front):
    asks = {"Origin": "https://platform.i-guide.io", "Access-Control-Request-Method": "GET"}
    for route in ("/agent/chat/turns", f"/agent/chat/turns/{KEY}/events"):
        said = front[0].options(route, headers=asks).headers
        assert said.get("Access-Control-Allow-Origin") == asks["Origin"], route
        assert said.get("Access-Control-Allow-Credentials") == "true", route


def test_a_request_the_front_gets_twice_reaches_the_agent_once(front):
    client, turn, bodies = front
    first, second = post(client, turnKey=KEY), post(client, turnKey=KEY)
    turn.says("answer", None)
    assert events_in(first.get_data()) == events_in(second.get_data()) == [(1, "turn"), (2, "answer")]
    assert len(bodies) == 1


def test_a_turn_the_agent_refused_or_never_got_leaves_its_key_free(front, monkeypatch, store):
    client, turn, bodies = front
    assert client.post("/agent/chat/stream", json={"userQuery": "refuse", "turnKey": KEY}).status_code == 400
    assert not list(store.iterdir())
    monkeypatch.setenv("AGENT_GATEWAY_AGENT_URL", "http://127.0.0.1:9")
    assert post(client, turnKey=KEY).status_code == 502
    assert not list(store.iterdir())
    assert post(client, turnKey="short").status_code == 400


def test_a_turn_whose_agent_died_ends_with_an_error(front):
    client, turn, bodies = front
    answer = post(client, turnKey=KEY)
    turn.says("answer", RuntimeError("killed"))
    assert events_in(answer.get_data())[-1][1] == "error"
    assert client.get(f"/agent/chat/turns?keys={KEY}").get_json() == {"turns": {KEY: "ended"}}
