"""Gateway G3c: the gateway's final judges over an answer, on the gateway's own records
(docs/agent-architecture-changes.md, Stage G3c).

Off unless ``AGENT_GATEWAY_CHECKS`` is set on the front. A judge appends a correction in the
agent's one banner when the answer claims something the gateway's record does not hold.
"""
from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

pytest.importorskip("flask")
pytest.importorskip("requests")

from flask import Flask, Response  # noqa: E402

import api.server as server  # noqa: E402
from agent_runtime.client_profile import CHAT_ONLY_CORRECTION  # noqa: E402
from api import internal_routes  # noqa: E402
from gateway import checks  # noqa: E402

GW_TOKEN = "gw-token-for-tests"
TURN = "0123456789abcdef0123456789abcdef"
DENIES = "Here is the result. Add the layer to the map from the URL below."


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    for name in ("AGENT_MODE", "AGENT_CHAT_API_KEY", "AGENT_CHAT_ONLY_KEYS",
                 "AGENT_CHAT_ONLY_SOURCES", internal_routes.TOKEN_ENV, checks.ENV,
                 "AGENT_GATEWAY_STORAGE", "AGENT_VALIDATION", "AGENT_CODE_EXEC_SERVICE_URL",
                 "AGENT_CODE_PEER", "AGENT_DAILY_CREDIT_LIMIT", "AGENT_PUBLIC_FETCH_SERVICE_URL"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


# --- the judges ----------------------------------------------------------------------------------

def test_no_claim_no_correction():
    facts = checks.TurnFacts(map_delivered=True)
    assert checks.correct("Champaign County has 48 tracts.", facts) \
        == "Champaign County has 48 tracts."


def test_add_the_layer_is_corrected_only_when_the_gateway_saw_a_layer():
    assert checks.notes(DENIES, checks.TurnFacts()) == []
    for facts in (checks.TurnFacts(map_delivered=True), checks.TurnFacts(map_before=True)):
        fixed = checks.correct(DENIES, facts)
        assert fixed.startswith(DENIES) and checks.MAP_ALREADY_NOTE in fixed
        assert fixed.count("---") == 1 and "- Problem: Correction: " in fixed
        assert checks.correct(fixed, facts) == fixed          # never corrected twice


def test_chat_only_map_claim_uses_the_gateways_decision():
    text = "The tracts are shown on the map; zoom in to see them."
    assert checks.notes(text, checks.TurnFacts(chat_only=False)) == []
    fixed = checks.correct(text, checks.TurnFacts(chat_only=True))
    assert CHAT_ONLY_CORRECTION in fixed
    # The correction speaks of a map itself; it must not be read as a second claim.
    assert checks.correct(fixed, checks.TurnFacts(chat_only=True)) == fixed


def test_validation_off_turns_the_judges_off(env):
    assert checks.notes(DENIES, checks.TurnFacts(map_delivered=True, validation=False)) == []
    # Except the chat-only correction, which runs whatever validation says (stage 293).
    claim = "The tracts are shown on the map; zoom in to see them."
    assert checks.notes(claim, checks.TurnFacts(chat_only=True, validation=False)) == [CHAT_ONLY_CORRECTION]
    env.setenv("AGENT_VALIDATION", "0")
    assert checks.facts_for({}, {}).validation is False
    assert checks.facts_for({}, {"validation": True}).validation is True
    env.delenv("AGENT_VALIDATION")
    assert checks.facts_for({}, {"validation": "off"}).validation is False


def test_code_ran_is_judged_by_the_services_record():
    text = "I ran the script and the mean is 4.2.\n\n```python\nprint(4.2)\n```"

    def facts(ran, known=True):
        return checks.TurnFacts(turn_id=TURN, code_runs_known=known, code_runs=lambda t: ran)

    assert checks.CODE_NOT_RUN_NOTE in checks.correct(text, facts([]))
    assert checks.notes(text, facts([{"run": "agentexec_1"}])) == []
    assert checks.notes(text, facts(None)) == []              # the record cannot be read
    assert checks.notes(text, facts([], known=False)) == []   # runs do not pass the service
    # A tool described as "run" is not a code run.
    assert checks.notes("I ran the buffer and found 12 schools.", facts([])) == []


def test_facts_know_when_code_runs_pass_the_service(env):
    assert checks.facts_for({}, {}).code_runs_known is False
    env.setenv("AGENT_CODE_EXEC_SERVICE_URL", "http://code-exec:5057")
    assert checks.facts_for({}, {}).code_runs_known is True
    # A CLI code peer ran code the service never saw until stage 171; naming one changes nothing.
    assert checks.facts_for({}, {"codePeer": "claude"}).code_runs_known is True
    env.setenv("AGENT_CODE_PEER", "opencode")
    assert checks.facts_for({}, {}).code_runs_known is True


def test_fetched_data_is_named_or_the_gateways_record_names_it():
    """Stage 286: a turn that downloaded data through the fetch proxy names where it came from."""
    got = [{"url": "https://tigerweb.geo.census.gov/q", "final": "https://tigerweb.geo.census.gov/q",
            "host": "tigerweb.geo.census.gov", "status": 200, "bytes": 812},
           {"url": "https://overpass-api.de/x", "refused": "not an approved source"},
           {"url": "https://data.cityofchicago.org/y", "host": "data.cityofchicago.org", "status": 503}]

    def facts(rows, known=True):
        return checks.TurnFacts(turn_id=TURN, fetches_known=known, fetches=lambda t: rows)

    text = "Champaign County's area is 2,582 km²."
    fixed = checks.correct(text, facts(got))
    assert checks.fetched_note(["tigerweb.geo.census.gov"]) in fixed
    # Only what was answered with data: a refusal and an error status are not sources.
    assert "overpass" not in fixed.split("---")[-1] and "chicago" not in fixed.split("---")[-1]
    assert checks.correct(fixed, facts(got)) == fixed                  # never twice
    for named in ("Source: tigerweb.geo.census.gov", "from the U.S. Census Bureau (census.gov)",
                  "[TIGERweb](https://tigerweb.geo.census.gov/arcgis/rest)"):
        assert checks.notes(f"{text} {named}", facts(got)) == []
    assert checks.notes(text, facts([])) == []                        # nothing fetched
    assert checks.notes(text, facts(None)) == []                      # the record cannot be read
    assert checks.notes(text, facts(got, known=False)) == []          # fetches do not pass the proxy
    assert checks.notes(text, checks.TurnFacts(fetches_known=True, fetches=lambda t: got,
                                               validation=False)) == []


def test_facts_know_when_fetches_pass_the_proxy_and_read_its_record(env, tmp_path):
    from gateway.fetch_proxy import records

    assert checks.facts_for({}, {}).fetches_known is False
    env.setenv("AGENT_PUBLIC_FETCH_SERVICE_URL", "http://fetch-proxy:5059")
    facts = checks.facts_for({}, {})
    assert facts.fetches_known is True
    records.append({"turn": TURN, "url": "https://www2.census.gov/a.zip", "host": "www2.census.gov",
                    "status": 200, "bytes": 5})
    records.append({"turn": "another-turn-id-0000", "url": "https://x.example/b", "status": 200})
    assert [r["host"] for r in facts.fetches(TURN)] == ["www2.census.gov"]
    assert facts.fetches(None) is None


def test_a_correction_joins_the_agents_banner_instead_of_adding_one():
    from agent_runtime import verdict

    facts = checks.TurnFacts(map_delivered=True)
    with_problem = verdict.render(DENIES, [verdict.Finding("gate", verdict.PROBLEM, "A number.")])
    fixed = checks.correct(with_problem, facts)
    assert fixed.count("\n\n---\n\n") == 1 and fixed.count("Check this answer") == 1
    assert "- Problem: A number." in fixed and checks.MAP_ALREADY_NOTE in fixed
    incomplete = verdict.render(DENIES, [verdict.Finding("peer", verdict.NOTE, "search failed")])
    assert "may be incomplete" in incomplete
    fixed = checks.correct(incomplete, facts)
    assert fixed.count("\n\n---\n\n") == 1 and "Check this answer" in fixed
    assert "may be incomplete" not in fixed and "search failed" in fixed


# --- the stream ----------------------------------------------------------------------------------

def _events(answer):
    return [server._sse_event("turn", {"turn_id": TURN}),
            server._sse_event("status", {"status": "Started"}),
            server._sse_event("map_layer", {"id": "l1", "geojson": {"type": "FeatureCollection",
                                                                   "features": []}}),
            server._sse_event("answer", {"type": "result", "answer": answer,
                                         "detail": {"answer": answer}}),
            server._sse_event("result", {"answer": answer, "memoryId": "m"})]


def test_stream_judge_passes_other_events_byte_for_byte_and_corrects_the_answer():
    blocks = _events(DENIES)
    raw = "".join(blocks).encode()
    judge = checks.StreamJudge(checks.TurnFacts(), server._sse_event)
    out = b""
    for i in range(0, len(raw), 7):                  # arbitrary chunking, mid-event
        out += judge.feed(raw[i:i + 7])
    out += judge.finish()
    assert judge.facts.map_delivered and judge.facts.turn_id == TURN and judge.corrected == 2
    got = out.decode().split("\n\n")[:-1]
    assert [g + "\n\n" for g in got[:3]] == blocks[:3]
    answer = json.loads(got[3].split("data: ", 1)[1])
    result = json.loads(got[4].split("data: ", 1)[1])
    assert checks.MAP_ALREADY_NOTE in answer["answer"] == answer["detail"]["answer"]
    assert checks.MAP_ALREADY_NOTE in result["answer"] and result["memoryId"] == "m"


def test_stream_judge_leaves_a_clean_stream_untouched():
    raw = "".join(_events("All 48 tracts are on the map.")).encode() + b": keepalive\n\n"
    judge = checks.StreamJudge(checks.TurnFacts(), server._sse_event)
    assert judge.feed(raw[:50]) + judge.feed(raw[50:]) + judge.finish() == raw
    assert judge.corrected == 0


# --- the front -----------------------------------------------------------------------------------

def _front(env, answer, record=None):
    from gateway.front import server as front_server
    from werkzeug.serving import make_server

    app = Flask("fake-agent")
    calls = []

    @app.route("/internal/agent/chat/stream", methods=["POST"])
    def internal():
        from flask import request
        calls.append(request.get_json())

        def gen():
            yield from _events(answer)
            if record is not None:
                yield "event: gateway_turn_record\ndata: " + json.dumps(record) + "\n\n"
        return Response(gen(), mimetype="text/event-stream")

    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    env.setenv("AGENT_GATEWAY_AGENT_URL", f"http://127.0.0.1:{srv.server_port}")
    env.setenv(internal_routes.TOKEN_ENV, GW_TOKEN)
    env.setenv("AGENT_MODE", "local")
    return front_server.app.test_client(), calls


def test_checks_are_off_by_default_and_the_stream_is_the_agents(env):
    client, _ = _front(env, DENIES)
    assert not checks.enabled()
    body = client.post("/agent/chat/stream", json={"userQuery": "q"}).get_data()
    assert body == "".join(_events(DENIES)).encode()


def test_front_corrects_the_answer_from_the_layer_it_relayed(env):
    env.setenv(checks.ENV, "1")
    client, _ = _front(env, DENIES)
    text = client.post("/agent/chat/stream", json={"userQuery": "q"}).get_data(as_text=True)
    result = json.loads(text.strip().split("\n\n")[-1].split("data: ", 1)[1])
    assert checks.MAP_ALREADY_NOTE in result["answer"]
    assert "".join(_events(DENIES)[:3]) in text               # earlier events untouched


def test_front_decides_chat_only_and_judges_by_it(env):
    env.setenv(checks.ENV, "1")
    env.setenv("AGENT_CHAT_ONLY_KEYS", "platform-key")
    client, calls = _front(env, "The result is shown on the map.")
    text = client.post("/agent/chat/stream", json={"userQuery": "q"},
                       headers={"X-API-KEY": "platform-key"}).get_data(as_text=True)
    assert calls[-1]["chatOnly"] is True
    result = json.loads(text.strip().split("\n\n")[-1].split("data: ", 1)[1])
    assert CHAT_ONLY_CORRECTION in result["answer"]


def test_the_stored_answer_is_the_corrected_one(env, monkeypatch):
    from gateway.front import server as front_server
    from rag_pipeline import memory_module

    env.setenv(checks.ENV, "1")
    env.setenv("AGENT_GATEWAY_STORAGE", "1")
    writes = {}
    monkeypatch.setattr(front_server, "load_history",
                        lambda data, user: ({"memoryId": "m", "history": []}, {}, None))
    monkeypatch.setattr(memory_module, "update_memory", lambda mid, **k: writes.update(memory=k))
    monkeypatch.setattr(memory_module, "save_turn_trace",
                        lambda mid, **k: writes.update(trace=k) or {})
    record = {"memory_id": "m",
              "trace": {"thread_id": "t", "query": "q", "events": [], "answer": DENIES,
                        "model": None, "provider": None, "usage": None},
              "memory": {"user_query": "q", "message_id": "m1", "answer": DENIES, "elements": [],
                         "usage": None}}
    client, _ = _front(env, DENIES, record=record)
    client.post("/agent/chat/stream", json={"userQuery": "q"}).get_data()
    assert checks.MAP_ALREADY_NOTE in writes["memory"]["answer"]
    assert checks.MAP_ALREADY_NOTE in writes["trace"]["answer"]


def test_the_judges_fire_with_every_answer_check_in_the_agent_left_out(env):
    """The plan's "a plugin that removes a check inside the loop does not stop the gateway's check
    from firing": with every plugin that carries an answer check left out of the agent's registry,
    so no check inside the loop could run, the front still corrects both claims."""
    from agent_runtime import plugins
    from agent_runtime.plugins.host import reset_registry

    reset_registry()
    try:
        checking = sorted(p.id for p in plugins.registry().plugins() if p.turn_end_check)
        assert checking, "some plugin carries an answer check to leave out"
        env.setenv("AGENT_PLUGINS_DISABLED", ",".join(checking))
        reset_registry()
        assert not [p.id for p in plugins.registry().plugins() if p.turn_end_check]
        env.setenv(checks.ENV, "1")
        env.setenv("AGENT_CHAT_ONLY_KEYS", "platform-key")
        client, _ = _front(env, DENIES)
        text = client.post("/agent/chat/stream", json={"userQuery": "q"}).get_data(as_text=True)
        assert checks.MAP_ALREADY_NOTE in json.loads(
            text.strip().split("\n\n")[-1].split("data: ", 1)[1])["answer"]
        client, _ = _front(env, "The result is shown on the map.")
        text = client.post("/agent/chat/stream", json={"userQuery": "q"},
                           headers={"X-API-KEY": "platform-key"}).get_data(as_text=True)
        assert CHAT_ONLY_CORRECTION in json.loads(
            text.strip().split("\n\n")[-1].split("data: ", 1)[1])["answer"]
    finally:
        env.delenv("AGENT_PLUGINS_DISABLED", raising=False)
        reset_registry()
