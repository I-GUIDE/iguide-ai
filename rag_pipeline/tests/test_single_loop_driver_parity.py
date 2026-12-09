"""The single loop's turn without LangGraph (stage 196): ``run_single_loop`` walks the same nodes
the compiled graph runs, and every scripted turn here ends in the same state with the same events
through either driver.

The maintainer's condition (2026-12-04): "Answers, verdicts, sources and the event sequence are
identical on the parity set." The set covers each way the graph's edges can go in single mode: one
pass, a re-grounding pass back through the supervisor, a question that ends the turn, a loop that
raises, a composition that raises, and the clarification gate asking first. Fully stubbed, as
test_regrounding_turn_record.py is: no network, no keys."""
from __future__ import annotations

import json

import pytest

from agent_runtime import single_loop
from agent_runtime.supervisor import graph as g

from .test_regrounding_turn_record import (ANSWER_1, COUNTIES_AUDIT, FIRST_PASS, GROUNDED, QUERY,
                                           SECOND_PASS, scripted_producers)

VOLATILE = {"turn_log_id", "checkpoint_thread_id"}


@pytest.fixture(autouse=True)
def quiet_ledger(monkeypatch):
    import agent_runtime.session_memory as sm

    monkeypatch.setattr(sm, "get_session_actions", lambda tid: [])
    monkeypatch.setattr(sm, "append_session_actions", lambda tid, new: None)


def _turn(monkeypatch, runner, *, audits=(GROUNDED,), passes=(FIRST_PASS,), answers=(ANSWER_1,),
          analyze_raises=False, synthesize_raises=False, question=None):
    events, seen = [], {"audits": 0, "analyze": 0, "answers": 0}

    def capture(event, payload=None, **kw):
        payload = payload or {}
        events.append((event, kw.get("node"), payload.get("stage"), payload.get("route"),
                       payload.get("message")))

    monkeypatch.setattr(g, "emit_trace_event", capture)

    def fake_audit(q, answer, evidence, *, llm=None, execution_context=None):
        i = seen["audits"]
        seen["audits"] += 1
        return json.loads(json.dumps(audits[min(i, len(audits) - 1)]))

    monkeypatch.setattr(g, "audit_answer_grounding", fake_audit)
    monkeypatch.setattr(g, "_producing_tools", scripted_producers)

    def peer(q, ev, st):
        i = seen["analyze"]
        seen["analyze"] += 1
        if analyze_raises:
            raise RuntimeError("the loop died")
        out = json.loads(json.dumps(passes[min(i, len(passes) - 1)]))
        if question:
            out["question"] = question
        return out

    def synthesize(q, ev, ar, cr, ch, pa=None):
        if synthesize_raises:
            raise RuntimeError("the writer died")
        i = seen["answers"]
        seen["answers"] += 1
        return answers[min(i, len(answers) - 1)]

    state = runner(QUERY, llm=lambda p: "x", thread_id="sess-parity", unified_peer=True,
                   decide_fn=single_loop.decide, search_fn=single_loop._no_search,
                   code_fn=single_loop._no_code, analyze_fn=peer, synthesize_fn=synthesize,
                   do_rerank=False)
    kept = {k: v for k, v in state.items() if k not in VOLATILE}
    return json.loads(json.dumps(kept, sort_keys=True, default=str)), events, seen


SCENARIOS = {
    "one pass": {},
    "a re-grounding pass": {"audits": (COUNTIES_AUDIT, GROUNDED), "passes": (FIRST_PASS, SECOND_PASS)},
    "a question ends the turn": {"question": {"kind": "ask_user", "question": "Which Champaign?",
                                              "options": [{"label": "the county"},
                                                          {"label": "the city"}]}},
    "the loop raises": {"analyze_raises": True},
    "the composition raises": {"synthesize_raises": True},
}


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_both_drivers_end_the_same_turn_the_same_way(monkeypatch, name):
    graph_state, graph_events, graph_seen = _turn(monkeypatch, g.run_supervisor, **SCENARIOS[name])
    plain_state, plain_events, plain_seen = _turn(monkeypatch, g.run_single_loop, **SCENARIOS[name])
    assert plain_events == graph_events
    assert plain_seen == graph_seen
    for key in ("final_answer", "verdict", "audit", "actions", "evidence", "question", "distilled"):
        assert plain_state.get(key) == graph_state.get(key), key
    assert plain_state == graph_state


def test_the_scenarios_take_the_routes_they_name(monkeypatch):
    state, _, seen = _turn(monkeypatch, g.run_single_loop, **SCENARIOS["a re-grounding pass"])
    assert seen["analyze"] == 2 and state["actions"].count("analyze") == 2
    state, events, _ = _turn(monkeypatch, g.run_single_loop, **SCENARIOS["a question ends the turn"])
    assert state["question"]["question"] == "Which Champaign?"
    assert not any(e[0] == "node_started" and e[1] == "synthesize" for e in events), \
        "a question is not composed"
    state, _, _ = _turn(monkeypatch, g.run_single_loop, **SCENARIOS["the composition raises"])
    assert state["final_answer"].startswith("I could not compose an answer")


def test_the_clarification_gate_asks_first_in_both(monkeypatch):
    from agent_runtime import clarify_policy

    monkeypatch.setattr(clarify_policy, "policy", lambda: "ask")
    monkeypatch.setattr(clarify_policy, "resolved_query", lambda q, t, history=None: None)
    monkeypatch.setattr(clarify_policy, "gate",
                        lambda q, h, t, llm: {"ask": True, "question": "Which county?"})
    graph_state, graph_events, graph_seen = _turn(monkeypatch, g.run_supervisor)
    plain_state, plain_events, plain_seen = _turn(monkeypatch, g.run_single_loop)
    assert plain_state["final_answer"] == "Which county?" and plain_seen["analyze"] == 0
    assert (plain_state, plain_events, plain_seen) == (graph_state, graph_events, graph_seen)


def test_the_single_loop_no_longer_compiles_a_graph(monkeypatch):
    monkeypatch.setattr(g, "build_supervisor_graph",
                        lambda **kw: pytest.fail("the single loop compiled the graph"))
    state, _, _ = _turn(monkeypatch, g.run_single_loop)
    assert state["final_answer"] and "checkpoint_thread_id" not in state


def test_a_walk_that_never_ends_is_stopped(monkeypatch):
    nodes = g.Nodes(supervisor=lambda s: {"next_action": "search"}, search=lambda s: {},
                    analyze=lambda s: {}, code=lambda s: {}, synthesize=lambda s: {},
                    clarify=lambda s: {}, ask=lambda s: {})
    with pytest.raises(g.DriveLimitReached):
        g.drive(nodes, {}, clarify=False)
