"""Stage 400: the load test reads turns as the page does, and says why a run did not pass (``gis_harness/load_test.py``).

The server here is small, but its turns are written and read by the real ``gateway/turn_jobs.py``."""
import json
import threading
import time

import pytest
from flask import Flask, jsonify, request
from werkzeug.serving import make_server

from gateway import turn_jobs
from gis_harness import load_test

ANA, BEN = {"Authorization": "Bearer token-of-ana"}, {"Authorization": "Bearer token-of-ben"}


def event(name, **data):
    return f"event: {name}\ndata: {json.dumps(data)}\n\n"


class Server:
    """Answers as the question says, and remembers who asked."""

    def __init__(self):
        self.asked, self.read, self.health, self.go = [], [], (200, 0.0), threading.Event()
        self.lost = 0                       # so many requests are begun, and their answer is cut off
        app = Flask(__name__)
        app.register_blueprint(turn_jobs.make_blueprint())
        app.before_request(lambda: self.read.append(request.full_path) if request.method == "GET" else None)
        app.add_url_rule("/health", view_func=self._health)
        app.add_url_rule("/agent/chat/stream", view_func=self._chat, methods=["POST"])
        self.srv = make_server("127.0.0.1", 0, app, threaded=True)
        self.base = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def _health(self):
        status, seconds = self.health
        time.sleep(seconds)
        return "ok", status

    def _chat(self):
        body = request.get_json()
        self.asked.append({**body, "who": request.headers.get("Authorization")})
        if "refused" in body["userQuery"]:
            return jsonify({"error": "You have spent today's credits.", "code": "daily_limit"}), 429
        if "broken" in body["userQuery"]:
            return "<html>502 Bad Gateway</html>", 502
        answer = turn_jobs.respond(body, None, lambda: self._turn(body["userQuery"]))
        if self.lost:
            self.lost -= 1
            request.environ["werkzeug.socket"].shutdown(2)
        return answer

    def _turn(self, question):
        if "waits" in question:
            yield event("status", status="Waiting", message="Waiting for a free place")
            time.sleep(0.3)
        yield event("node", type="node_started", stage="analyze", detail={"stage": "analyze"})
        if "held" in question:
            self.go.wait(5)
        yield event("analysis", type="tool_call", detail={"name": "admin_boundary"})
        if "fails" in question:
            yield event("node", type="node_completed", detail={"status": "error", "message": "The model failed."})
        if "silent" not in question:
            yield event("result", answer="It is 42.", usage={"cost_coins": 0.02, "cost_usd": 0.0})


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    for name in ("AGENT_CHAT_API_KEY", "AGENT_MODE", load_test.TOKENS_FILE):
        monkeypatch.delenv(name, raising=False)
    s = Server()
    yield s
    s.go.set()
    s.srv.shutdown()


def go(server, questions, *, people=({},), at_once=2, turns=None, leave=0.0, deadline_s=20, health_s=2):
    return load_test.run(server.base, questions, people, at_once=at_once, turns=turns or len(questions), leave=leave,
                         deadline_s=deadline_s, health_s=health_s, away_s=0.1, say=lambda line: None)


def test_a_good_run_passes_and_says_how_long_and_how_much(server):
    turns, text, found = go(server, ["how many", "this waits"], turns=6)
    assert found == [] and "**Passed.**" in text
    assert [t["answer"] for t in turns] == ["It is 42."] * 6 and all(t["tools"] == 1 for t in turns)
    waited = [t["waited_s"] for t in turns if t["waits"]]
    assert len(waited) == 3 and all(0.2 < w < 5 for w in waited)
    assert "Waited for a place | 3 questions" in text and "0.12 coins" in text and "0.020 credits an answer" in text
    assert len({t["threadId"] for t in server.asked}) == 6, "each in a conversation of its own"


def test_a_page_that_is_closed_comes_back_to_the_same_turn(server):
    done = []
    threading.Thread(target=lambda: done.append(go(server, ["it is held"], leave=1.0)), daemon=True).start()
    until = time.monotonic() + 10
    while not any("/events" in path for path in server.read) and time.monotonic() < until:
        time.sleep(0.01)
    server.go.set()
    while not done and time.monotonic() < until:
        time.sleep(0.01)
    (turn,), text, found = done[0]
    assert turn["left"] and turn["answer"] == "It is 42." and found == []
    assert turn["tools"] == 1, "nothing is missed and nothing counted twice"
    assert [p.split("?")[1] for p in server.read if "/events" in p] == ["after=1"], "from the last event it had"
    assert len(server.asked) == 1 and "| 1, of which 1 answered |" in text


def test_only_the_share_that_was_asked_for_is_left(server):
    turns, _, _ = go(server, ["how many"], turns=8, leave=0.25)
    assert sum(t["left"] for t in turns) == 2


def test_a_question_whose_connection_is_lost_is_one_turn(server):
    server.lost = 1
    (turn,), _, found = go(server, ["how many"])
    assert turn["breaks"] == 1 and turn["answer"] == "It is 42." and found == []
    assert len({a["turnKey"] for a in server.asked}) == 1


@pytest.mark.parametrize("question, why", [
    ("refused", "HTTP 429: daily_limit"), ("broken", "HTTP 502: an answer that is not the agent's"),
    ("this fails", "a step failed: The model failed."), ("silent", "the turn ended without an answer")])
def test_a_question_without_an_answer_is_told_with_its_reason(server, question, why):
    _, text, found = go(server, ["how many", question])
    assert f"1 of 2 questions got no answer: 1 × {why}" in found[0] and "Did not pass" in text
    assert any("5xx" in f for f in found) == (question == "broken")


def test_a_turn_past_its_deadline_is_given_up(server):
    began = time.monotonic()
    (turn,), _, found = go(server, ["it is held"], deadline_s=0.5, leave=1.0)
    assert "no answer after" in turn["error"]
    assert found and time.monotonic() - began < 8


@pytest.mark.parametrize("health, why", [((503, 0.0), "/health failed"), ((200, 0.3), "/health took longer than 0.1 s")])
def test_a_server_that_is_up_only_in_part_does_not_pass(server, health, why):
    server.health = health
    _, _, found = go(server, ["how many"], health_s=0.1)
    assert len(found) == 1 and found[0].startswith(why)


def test_people_take_turns_and_their_tokens_are_not_written_down(server, monkeypatch, tmp_path, capsys):
    tokens = tmp_path / "tokens"
    tokens.write_text("token-of-ana\n\ntoken-of-ben\n")
    monkeypatch.setenv(load_test.TOKENS_FILE, str(tokens))
    assert load_test.who_asks() == [ANA, BEN]
    questions = tmp_path / "questions"
    questions.write_text("how many\nthis fails\n")
    code = load_test.main(["--base-url", server.base + "/", "--at-once", "2", "--turns", "4", "--questions", str(questions),
                           "--out", str(tmp_path / "out"), "--leave", "0"])
    assert code == 1, "so a script can tell"
    assert sorted(a["who"] for a in server.asked) == [ANA["Authorization"]] * 2 + [BEN["Authorization"]] * 2
    written = "".join(p.read_text() for p in (tmp_path / "out").iterdir()) + capsys.readouterr().out
    assert "from 2 signed-in people" in written and "token-of" not in written


def test_a_server_with_a_key_gets_it_and_one_without_gets_nothing(monkeypatch):
    monkeypatch.delenv(load_test.TOKENS_FILE, raising=False)
    monkeypatch.setenv("AGENT_CHAT_API_KEY", "k")
    assert load_test.who_asks() == [{"X-API-KEY": "k"}]
    monkeypatch.delenv("AGENT_CHAT_API_KEY")
    assert load_test.who_asks() == [{}]
