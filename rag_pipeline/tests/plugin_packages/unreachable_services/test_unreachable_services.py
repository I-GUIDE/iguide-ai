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
OTHERS = ["admin_boundary", "web_search"]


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
