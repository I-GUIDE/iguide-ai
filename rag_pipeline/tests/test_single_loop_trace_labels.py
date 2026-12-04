"""What the trace says in a single-loop turn (stage 211).

Reported from the prototype at 55943f0, on a notebook turn under ``AGENT_LOOP=single``: the user saw
"Routing the request / Routed to the full agent / Supervisor started / Next: analyze / Running
analysis workflow / … / Analysis workflow complete / Next: done / … / Supervisor finished" and read
it as the multi-agent version running. It was not: the turn is one loop with its tools, behind the
fixed route (``single_loop.decide``), and no model routes anything. The labels were the peers'.

In a single-loop turn the visible text now says what runs. Event names, stages, nodes and routes
are unchanged, because clients read the lifecycle by those. The peers, frozen, keep their labels."""
from __future__ import annotations

from typing import Any, List

import pytest

from agent_runtime import single_loop
from agent_runtime.supervisor import graph as g

from .test_single_loop_driver_parity import SCENARIOS, _turn, quiet_ledger  # noqa: F401

PEERS_WORDING = ("supervisor", "routed", "routing", "next:", "analysis workflow", "peer",
                 "analyze", "synthesize")


def _visible(events) -> List[str]:
    return [m for (_e, _n, _s, _r, m) in events if m]


@pytest.fixture
def single(monkeypatch):
    monkeypatch.setenv("AGENT_LOOP", "single")


@pytest.fixture
def peers(monkeypatch):
    monkeypatch.setenv("AGENT_LOOP", "peers")


# --- a whole single-loop turn -------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_a_single_loop_turn_says_nothing_about_peers(monkeypatch, single, name):
    _state, events, _ = _turn(monkeypatch, g.run_single_loop, **SCENARIOS[name])
    shown = _visible(events)
    assert shown, "the turn emitted visible lines"
    leaked = [m for m in shown if any(w in m.lower() for w in PEERS_WORDING)]
    assert leaked == []


def test_it_says_the_agent_works_with_its_tools(monkeypatch, single):
    _state, events, _ = _turn(monkeypatch, g.run_single_loop)
    shown = _visible(events)
    assert single_loop.TRACE["Running analysis workflow"] in shown
    assert single_loop.TRACE["Analysis workflow complete"] in shown


def test_the_keys_a_client_reads_are_unchanged(monkeypatch, single):
    """Only the text moves: the supervisor still completes with its route, the loop's node is
    still `analyze`."""
    _state, events, _ = _turn(monkeypatch, g.run_single_loop)
    keys = [(e, n, s, r) for (e, n, s, r, _m) in events]
    assert ("node_completed", "supervisor", "supervisor", "analyze") in keys
    assert ("node_completed", "supervisor", "supervisor", "done") in keys
    assert ("node_started", "analyze", "analyze", None) in keys
    assert ("node_completed", "analyze", "analyze", None) in keys


# --- the frozen peers keep theirs ---------------------------------------------------------------


def test_the_peers_keep_their_labels(peers):
    for old in single_loop.TRACE:
        assert single_loop.say(old) == old


def test_a_reason_after_next_is_kept_whole_for_the_peers(peers):
    assert single_loop.say("Next: search") == "Next: search"


def test_a_text_the_table_does_not_name_is_left_alone(single):
    assert single_loop.say("Composing answer") == "Composing answer"
    assert single_loop.say("Asking deepseek-v4-flash") == "Asking deepseek-v4-flash"


def test_the_request_choice_wins_over_the_environment(monkeypatch):
    monkeypatch.setenv("AGENT_LOOP", "peers")
    token = single_loop.set_requested("single")
    try:
        assert single_loop.say("Supervisor started") == single_loop.TRACE["Supervisor started"]
    finally:
        single_loop.reset_requested(token)


def test_a_failure_and_a_second_pass_keep_their_detail(single):
    assert single_loop.say("analyze peer failed: RuntimeError: x") == "The agent's run failed: RuntimeError: x"
    assert single_loop.say("answer not grounded — re-running analyze to establish: six counties") \
        == "answer not grounded — the agent runs again to establish: six counties"


def test_no_single_loop_label_uses_peers_wording():
    for new in [*single_loop.TRACE.values(), *single_loop.TRACE_OPENINGS.values()]:
        assert not any(w in new.lower() for w in PEERS_WORDING), new


# --- the wrapper and the triage -----------------------------------------------------------------


def _orchestration_lines(monkeypatch) -> List[Any]:
    from types import SimpleNamespace

    import agent_runtime.supervisor.orchestration as orch

    lines: List[Any] = []
    monkeypatch.setattr(orch, "emit_trace_event",
                        lambda event, data=None, **kw: lines.append((event, kw.get("node"),
                                                                     (data or {}).get("message"))))
    canned = lambda query, **kw: {"final_answer": "ok", "audit": {}}  # noqa: E731
    monkeypatch.setattr(g, "run_supervisor", canned)
    monkeypatch.setattr(g, "run_single_loop", canned)
    cfg = SimpleNamespace(llm=object(), thread_id="t-1", code_peer=None, skill_roots=None,
                          tool_strategy="granular", include_mcp_tools=False, mcp_modules=None,
                          enabled_search_methods=None, code_exec=False, input_file_ids=[],
                          code_peer_model=None, unified_peer=None)
    orch.run_supervisor_orchestration("q", [], cfg)
    return lines


def test_the_wrapper_names_the_agent_in_a_single_loop_turn(monkeypatch, single):
    lines = _orchestration_lines(monkeypatch)
    assert [(e, n) for e, n, _ in lines] == [("node_started", "orchestrate"),
                                            ("node_completed", "orchestrate")]
    texts = [m for *_, m in lines]
    assert texts == [single_loop.TRACE["Supervisor started"], single_loop.TRACE["Supervisor finished"]]


def test_the_wrapper_names_the_supervisor_for_the_peers(monkeypatch, peers):
    assert [m for *_, m in _orchestration_lines(monkeypatch)] == ["Supervisor started",
                                                                   "Supervisor finished"]


def _triage_lines(monkeypatch, query: str) -> List[str]:
    import agent_runtime.orchestrator_graph as og

    lines: List[str] = []
    monkeypatch.setattr(og, "emit_trace_event",
                        lambda event, data=None, **kw: lines.append((data or {}).get("message")))
    graph = og.build_orchestrator_graph(llm=None, checkpointer=None)
    graph.builder.nodes["triage"].runnable.invoke({"query": query})
    return lines


def test_triage_says_where_the_request_went(monkeypatch, single):
    lines = _triage_lines(monkeypatch, "Map the census tracts of Champaign County by population")
    assert lines == [single_loop.TRACE["Routing the request"], single_loop.TRACE["Routed to the full agent"]]


def test_triage_for_the_peers_is_unchanged(monkeypatch, peers):
    lines = _triage_lines(monkeypatch, "Map the census tracts of Champaign County by population")
    assert lines == ["Routing the request", "Routed to the full agent"]


def test_triage_on_a_capability_question(monkeypatch, single):
    lines = _triage_lines(monkeypatch, "What tools do you have?")
    assert lines == [single_loop.TRACE["Routing the request"],
                     single_loop.TRACE["Routed to the capability summary"]]
