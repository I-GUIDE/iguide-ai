"""An answer that announces a step and takes none is handed back once (stage 201).

The maintainer's item 3. Measured by the prototype server session at 5558cae (every switchable
plugin off, deepseek-v4-flash, single loop): of four questions, three ended with 0 tool calls
and a promise as the whole answer. The distance question gave "Let me geocode both places first."
(1.3 s). The flooding datasets question took 2.8 s and the slope question 2.1 s. The turn ended
there, and nothing caught it. The check is in the core because a plugin's check is gone in exactly
the case that produced it, with everything off."""
from __future__ import annotations

from typing import Any, List

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from agent_runtime import code_loop, plugins, streaming_trace as st, turn_log
from agent_runtime.code_loop import OwnPeerSession

from .test_code_loop import CHECK_TOOLS, ToolAwareFake, _call, _in_turn

ANSWER = "Chicago to Urbana is about 200 km in a straight line (roughly 125 miles)."


@pytest.fixture(autouse=True)
def _clean():
    code_loop.THREADS.clear()
    yield
    code_loop.THREADS.clear()


@pytest.fixture
def events(monkeypatch):
    seen: List[Any] = []
    monkeypatch.setattr(st, "emit_trace_event",
                        lambda name, data=None, **kw: seen.append((name, data or {})))
    return seen


def _single(replies, tools=()):
    turn = plugins.TurnContext(peer="analyze", thread_id="t", handles={"single_loop": True})
    return OwnPeerSession(ToolAwareFake(messages=iter(replies)), list(tools), "test", "t-promise",
                          step_context=turn)


def _fired(events):
    return [n for n, _ in events if n == "promise_without_action"]


@pytest.mark.parametrize("promise", [
    "Let me geocode both places first.",
    "I'll compute the slope from a DEM of the area.",
    "Sure. First, I will search for flooding datasets in Illinois:",
    "I'm going to fetch the boundary and then measure it.",
])
def test_a_promise_with_no_tool_call_is_handed_back_once(events, promise):
    session = _single([AIMessage(content=promise), AIMessage(content=ANSWER),
                       AIMessage(content="never")])
    run, _, _ = _in_turn(lambda: session.run("how far is Chicago from Urbana?"))
    assert run.answer == ANSWER and session.steps == 2
    assert len(_fired(events)) == 1
    told = [m.content for m in run.resp["messages"] if isinstance(m, HumanMessage)][-1]
    assert "no tool call" in told and "switched it off" in told


def test_with_no_tools_bound_it_still_fires(events):
    """The all-off case: nothing is bound, and the answer must say so or answer anyway."""
    session = _single([AIMessage(content="Let me geocode both places first."),
                       AIMessage(content="Geocoding is switched off for you, so I cannot look "
                                         "the places up; from memory, about 200 km.")])
    run, _, _ = _in_turn(lambda: session.run("how far is Chicago from Urbana?"))
    assert run.answer.startswith("Geocoding is switched off") and len(_fired(events)) == 1


def test_a_second_promise_ends_the_run(events):
    session = _single([AIMessage(content="Let me check."), AIMessage(content="Let me check again."),
                       AIMessage(content="never")])
    run, _, _ = _in_turn(lambda: session.run("q"))
    assert run.answer == "Let me check again." and session.steps == 2


@pytest.mark.parametrize("answer", [
    ANSWER + " Let me know if you want the driving distance.",
    "Let me explain: the slope is the rate of elevation change, in degrees or percent, computed "
    "from a DEM's neighbouring cells.",
    "I'll be brief: about 200 km.",
    ANSWER,
])
def test_an_answer_is_not_a_promise(events, answer):
    session = _single([AIMessage(content=answer), AIMessage(content="never")])
    run, _, _ = _in_turn(lambda: session.run("q"))
    assert run.answer == answer and not _fired(events)


def test_a_turn_that_called_a_tool_is_not_checked(events):
    session = _single([AIMessage(content="", tool_calls=[_call("geocode", {"places": ["Urbana"]}, 1)]),
                       AIMessage(content="Let me also look up Chicago."),
                       AIMessage(content="never")], tools=CHECK_TOOLS)
    run, _, _ = _in_turn(lambda: session.run("q"))
    assert run.answer == "Let me also look up Chicago." and not _fired(events)


def test_only_the_single_loop_is_checked(events):
    session = OwnPeerSession(ToolAwareFake(messages=iter([AIMessage(content="Let me check."),
                                                          AIMessage(content="never")])),
                             [], "test", "t-peer")
    run, _, _ = _in_turn(lambda: session.run("q"))
    assert run.answer == "Let me check." and not _fired(events)
