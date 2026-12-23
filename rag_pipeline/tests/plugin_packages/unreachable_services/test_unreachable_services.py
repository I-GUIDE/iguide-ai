"""The unreachable_services plugin (stage 143): while the rs-embed service does not answer, the
tools that need it are left out of the turn and the model is told why; while it answers, nothing
changes."""
from __future__ import annotations

import socket
import threading
import time

import pytest

from agent_runtime import plugins
from agent_runtime.plugins import TurnContext, packages
from agent_runtime.plugins.catalog import _kind
from agent_runtime.plugins.packages import unreachable_services as us

# The tools the two remote-sensing plugins bind, by name.
RS_TOOLS = ["list_embedding_models", "embed_region", "segment_region", "embedding_change",
            "compare_regions", "align_embedding_colors", "list_prediction_heads",
            "list_embedding_packages", "predict_for_region", "predict_from_package",
            "embed_zones", "fit_zone_model"]
OTHERS = ["overpass_search", "web_search"]


@pytest.fixture(autouse=True)
def _fresh():
    us.forget()
    yield
    us.forget()


def _probe(monkeypatch, answers):
    calls = []

    def probe():
        calls.append(1)
        return answers[min(len(calls), len(answers)) - 1]

    monkeypatch.setitem(us.PROBES, "rs_embed", probe)
    return calls


def test_while_the_service_answers_nothing_is_left_out_and_nothing_is_said(monkeypatch):
    _probe(monkeypatch, [(True, "")])
    turn = TurnContext(peer="analyze")
    assert us.restrict(turn, RS_TOOLS + OTHERS) == []
    assert us.prompt_sections(turn) is None


def test_while_it_does_not_the_tools_that_need_it_go_and_the_model_is_told(monkeypatch):
    _probe(monkeypatch, [(False, "no answer within 3 s")])
    turn = TurnContext(peer="analyze")
    dropped = us.restrict(turn, RS_TOOLS + OTHERS)
    assert sorted(dropped) == sorted(set(RS_TOOLS) - {"align_embedding_colors", "fit_zone_model"})
    section = us.prompt_sections(turn)
    assert "satellite-embedding service" in section and "no answer within 3 s" in section


def test_through_the_registry_the_turn_keeps_the_tools_that_work_without_it(monkeypatch):
    _probe(monkeypatch, [(False, "could not be reached (ConnectionError)")])
    from langchain_core.tools import StructuredTool

    tools = [StructuredTool.from_function(lambda: "x", name=n, description=n)
             for n in RS_TOOLS + OTHERS]
    turn = TurnContext(peer="analyze")
    kept = plugins.registry().restrict(tools, turn)
    assert sorted(t.name for t in kept) == sorted(["align_embedding_colors", "fit_zone_model"] + OTHERS)
    assert set(turn.handles["restricted"].values()) == {"unreachable_services"}


NEEDS = {
    "keyword_search": ["search"], "semantic_search": ["search", "embedding"], "spatial_search": ["search"],
    "neo4j_search": ["graph"], "neo4j_get_element_by_id": ["graph"], "neo4j_explore_related_nodes": ["graph"],
    "admin_boundary": ["census"], "dem_for_region": ["elevation"]}


@pytest.mark.parametrize("service", ["search", "embedding", "graph", "census", "elevation"])
def test_each_service_takes_only_its_own_tools_with_it(monkeypatch, service):
    monkeypatch.setitem(us.PROBES, service, lambda: (False, "could not be reached (ConnectionError)"))
    turn = TurnContext(peer="analyze")
    assert us.restrict(turn, [*NEEDS, *OTHERS]) == [t for t, needs in NEEDS.items() if service in needs]
    said = us.prompt_sections(turn)
    assert us.SERVICE_NAMES[service] in said and "says nothing about what there is" in said


def test_every_service_a_tool_declares_can_be_asked_and_has_a_name():
    from agent_runtime.plugins.builtin import TOOL_FLAGS

    declared = {s for f in TOOL_FLAGS.values() for s in f.service.split()}
    assert declared == set(us.PROBES) == set(us.SERVICE_NAMES)


def test_they_are_asked_at_the_same_time(monkeypatch):
    together = threading.Barrier(5, timeout=5)
    for service in ("search", "embedding", "graph", "census", "elevation"):
        monkeypatch.setitem(us.PROBES, service, lambda: (together.wait() >= 0, ""))
    assert us.restrict(TurnContext(peer="analyze"), list(NEEDS)) == []


def test_one_that_is_not_set_up_is_not_called_down(monkeypatch):
    for name in ("NEO4J_CONNECTION_STRING", "NEO4J_URI", "OPENSEARCH_NODE", "FLASK_EMBEDDING_URL"):
        monkeypatch.delenv(name, raising=False)
    assert us._probe_graph() == us._probe_search() == us._probe_embedding() == (False, us.NOT_SET_UP)
    monkeypatch.setenv("NEO4J_URI", "bolt://127.0.0.1:9")
    monkeypatch.setenv("NEO4J_ENABLED", "0")
    assert us._probe_graph() == (False, us.NOT_SET_UP)
    monkeypatch.setitem(us.PROBES, "graph", us._probe_graph)
    turn = TurnContext(peer="analyze")
    us.restrict(turn, list(NEEDS))
    assert "is not set up" in us.prompt_sections(turn) and "id not answer" not in us.prompt_sections(turn)


def test_a_public_service_has_to_be_slow_twice(monkeypatch):
    answers = [(False, f"{us.SLOW} 3 s"), (False, f"{us.SLOW} 3 s"), (True, ""), (False, f"{us.SLOW} 3 s"),
               (False, "could not be reached (ConnectionError)"), (True, "")]
    monkeypatch.setitem(us.PROBES, "census", lambda: answers.pop(0))
    minute = us.DOWN_TTL_S + 1
    assert [us.status("census", now=n * minute)[0] for n in (0, 1, 2)] == [True, False, True]
    later = 2 * minute + us.PUBLIC_UP_TTL_S
    assert us.status("census", now=later - 1) == (True, "") and len(answers) == 3
    assert [us.status("census", now=later + n * minute)[0] for n in (1, 2, 3)] == [True, False, True]


class _Server:
    """Answers each path with a status, and keeps what it was asked."""

    def __init__(self, status):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        asked = self.asked = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append((self.command, self.path, self.headers.get("Authorization")))
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()
            do_HEAD = do_GET

            def log_message(self, *_): pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.mark.parametrize("status, search, embedding", [
    (200, True, True), (404, "does not have the index", True), (401, "could not be reached", True),
    (503, "could not be reached", "answered HTTP 503")])
def test_the_servers_are_asked_as_the_searches_ask_them(monkeypatch, status, search, embedding):
    server = _Server(status)
    try:
        monkeypatch.setenv("OPENSEARCH_NODE", server.url)
        monkeypatch.setenv("OPENSEARCH_INDEX", "kb")
        monkeypatch.setenv("OPENSEARCH_USERNAME", "reader")
        monkeypatch.setenv("OPENSEARCH_PASSWORD", "x")
        monkeypatch.setenv("FLASK_EMBEDDING_URL", server.url + "/")
        for probe, wanted in ((us._probe_search, search), (us._probe_embedding, embedding)):
            up, why = probe()
            assert up is (wanted is True) and (up or wanted in why), (up, why)
            assert "reader" not in why and "127.0.0.1" not in why
    finally:
        server.close()
    assert server.asked[0][:2] == ("HEAD", "/kb") and server.asked[0][2].startswith("Basic ")
    assert server.asked[-1][:2] == ("GET", "/health")


def test_a_graph_that_is_not_there_is_down_within_the_probe_limit(monkeypatch):
    monkeypatch.setenv("AGENT_SERVICE_PROBE_TIMEOUT_S", "0.5")
    monkeypatch.setenv("NEO4J_URI", "bolt://127.0.0.1:9")
    monkeypatch.setenv("NEO4J_USER", "a")
    monkeypatch.setenv("NEO4J_PASSWORD", "b")
    started = time.monotonic()
    up, why = us._probe_graph()
    assert not up and "could not be reached" in why and time.monotonic() - started < 3


def test_an_answer_is_kept_for_a_while(monkeypatch):
    calls = _probe(monkeypatch, [(False, "down"), (True, "")])
    assert us.status("rs_embed", now=0.0) == (False, "down")
    assert us.status("rs_embed", now=us.DOWN_TTL_S - 1) == (False, "down")
    assert len(calls) == 1
    assert us.status("rs_embed", now=us.DOWN_TTL_S + 1) == (True, "")
    assert us.status("rs_embed", now=us.DOWN_TTL_S + us.UP_TTL_S) == (True, "")
    assert len(calls) == 2


def test_a_service_that_accepts_and_never_answers_is_down_within_the_probe_limit(monkeypatch):
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    held = []
    stop = threading.Event()

    def accept():
        conn, _ = server.accept()
        held.append(conn)
        stop.wait(10)

    threading.Thread(target=accept, daemon=True).start()
    import agent_runtime.rs_embed_tools as rs

    monkeypatch.setattr(rs, "RS_EMBED_URL", f"http://127.0.0.1:{server.getsockname()[1]}")
    monkeypatch.setattr(us, "PROBE_TIMEOUT_S", 0.5)
    started = time.monotonic()
    up, why = us._probe_rs_embed()
    took = time.monotonic() - started
    stop.set()
    server.close()
    assert not up and "no answer within 0.5 s" in why and took < 3


def test_it_is_discovered_as_a_narrowing_that_binds_nothing():
    found = {p.id for p in packages.discover()}
    assert "unreachable_services" in found
    assert us.PLUGIN.tools is None and _kind(us.PLUGIN) == "narrowing"


def test_the_probe_reads_its_time_limit_when_it_probes(monkeypatch):
    """Stage 312: read at each probe, not at import, so the gate's package rules pass it and a
    deployment's setting applies however the module was first imported."""
    monkeypatch.delenv("AGENT_SERVICE_PROBE_TIMEOUT_S", raising=False)
    assert us.probe_timeout() == us.PROBE_TIMEOUT_S
    monkeypatch.setenv("AGENT_SERVICE_PROBE_TIMEOUT_S", "7.5")
    assert us.probe_timeout() == 7.5
    monkeypatch.setenv("AGENT_SERVICE_PROBE_TIMEOUT_S", "soon")
    assert us.probe_timeout() == us.PROBE_TIMEOUT_S
