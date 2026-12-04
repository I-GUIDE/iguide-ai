"""A follow-up that reads its figures from an earlier turn's tool results is not cut (stage 199).

Measured by the prototype server session at 63b2fdb (the designed conversation, the "stable"
context arm, trial 2, turn 4, deepseek-v4-flash, single loop). The turn made no tool call and
answered from what the loop had seen two turns before: GEOID 17019001100 at 232.85 m and
17019010701 at 205.33 m, 27.5 m apart, all correct and all in turn 2's tool results (232.8534,
205.3294). The untraceable-figures guard replaced the answer with "6 of the 9 figures ... do not
appear in any result". It held the figures to this turn's results, the ledger's curated facts
(rounded: 232.9, 205.3) and the earlier answers, not to the tool results the model read in its own
history. The facts now include the tool results the single loop's stored history holds."""
from __future__ import annotations

import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agent_runtime import code_loop, single_loop
from agent_runtime.supervisor import graph as g
from agent_runtime.executor_factory import child_thread_id

from .test_regrounding_turn_record import GROUNDED, scripted_producers

THREAD = "sess-follow-up-199"
ANSWER = ("The highest tract is GEOID 17019001100 at 232.85 m and the lowest is GEOID 17019010701 "
          "at 205.33 m, so they are 27.5 m apart. The mean over all tracts was 218.4 m.")
TURN2 = json.dumps({"ok": True, "stdout": "17019001100 232.8534\n17019010701 205.3294\n"
                                          "mean 218.41\n"})


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    import agent_runtime.session_memory as sm

    monkeypatch.setattr(sm, "get_session_actions", lambda tid: [])
    monkeypatch.setattr(sm, "append_session_actions", lambda tid, new: None)
    monkeypatch.setattr(g, "audit_answer_grounding", lambda *a, **k: dict(GROUNDED))
    monkeypatch.setattr(g, "_producing_tools", scripted_producers)
    key = child_thread_id(THREAD, single_loop.THREAD_ROLE)
    yield key
    code_loop.THREADS.put(key, [])


def _turn():
    def peer(q, ev, st):
        return {"summary": "answered from the earlier results", "tool_calls": [], "tool_results": []}

    return g.run_single_loop("which tracts are highest and lowest, and how far apart?",
                             llm=lambda p: "x", thread_id=THREAD, unified_peer=True,
                             decide_fn=single_loop.decide, search_fn=single_loop._no_search,
                             code_fn=single_loop._no_code, analyze_fn=peer,
                             synthesize_fn=lambda *a, **k: ANSWER, do_rerank=False)


def test_figures_the_loop_read_two_turns_ago_ground_the_follow_up(quiet):
    code_loop.THREADS.put(quiet, [
        HumanMessage(content="elevation per tract"),
        AIMessage(content="", tool_calls=[{"name": "execute_code", "args": {}, "id": "c1"}]),
        ToolMessage(content=TURN2, tool_call_id="c1", name="execute_code"),
        AIMessage(content="Done."),
    ])
    assert _turn()["final_answer"].startswith("The highest tract")


def test_without_them_the_same_answer_is_still_cut(quiet):
    assert "could not compute this reliably" in _turn()["final_answer"]


def test_only_tool_results_count():
    """The model's own earlier messages are not a source; the earlier answers are matched through
    the chat history, as before."""
    key = child_thread_id("sess-only-tools", single_loop.THREAD_ROLE)
    code_loop.THREADS.put(key, [AIMessage(content="It is 232.85 m."),
                                ToolMessage(content=TURN2, tool_call_id="c1", name="execute_code")])
    try:
        got = single_loop.earlier_results("sess-only-tools")
    finally:
        code_loop.THREADS.put(key, [])
    assert got == [{"name": "execute_code", "tool_call_id": "c1", "content": TURN2}]
    assert single_loop.earlier_results(None) == [] and single_loop.earlier_results("nope") == []
