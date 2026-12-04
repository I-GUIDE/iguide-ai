"""A tool call written as text never reaches the user, and the loop is told once (stage 203).

Measured by the prototype server session at 213589c (deepseek-v4-flash, single loop, every
switchable plugin off, loopback local mode). Two of the four questions answered with DeepSeek's
own tool-call markup as the answer text: Q1 began "<｜DSML｜tool_calls> <｜DSML｜invoke
name="geocode_places"> …", and Q3 was the same. Q2 took 242.8 s and ended "Let me start with a
web search… <｜DSML｜tool_calls> <invoke name="web_search"> …". With no tools in the request,
Lumen's server parses nothing, and the template arrives as content. Stage 201's last-sentence rule
does not see it, because the reply ends in markup."""
from __future__ import annotations

from typing import Any, List

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from agent_runtime import code_loop, plugins, streaming_trace as st
from agent_runtime.code_loop import OwnPeerSession
from agent_runtime.runtime_utils import sanitize_answer_links, strip_tool_markup, tool_markup_names

from .test_code_loop import CHECK_TOOLS, ToolAwareFake, _in_turn

Q1 = ('<｜DSML｜tool_calls>\n<｜DSML｜invoke name="geocode_places">\n'
      '<｜DSML｜parameter name="places" string="false">["Chicago", "Urbana"]</｜DSML｜parameter>\n'
      '</｜DSML｜invoke>\n</｜DSML｜tool_calls>')
Q2 = ("Let me start with a web search for flooding datasets in Illinois.\n\n"
      '<｜DSML｜tool_calls>\n<invoke name="web_search">\n<parameter name="query">Illinois flood '
      "datasets</parameter>\n</invoke>")
V3 = ("<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>function<｜tool▁sep｜>dem_for_region\n"
      '```json\n{"area": "Urbana"}\n```<｜tool▁call▁end｜><｜tool▁calls▁end｜>')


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


def test_the_markup_is_read_in_each_shape():
    assert tool_markup_names(Q1) == ["geocode_places"]
    assert tool_markup_names(Q2) == ["web_search"]
    assert tool_markup_names(V3) == ["dem_for_region"]
    assert tool_markup_names("Chicago to Urbana is about 200 km.") == []
    assert tool_markup_names("Write <b>bold</b> with an <invoke> element?") == []


def test_it_never_reaches_the_user():
    assert strip_tool_markup(Q2) == "Let me start with a web search for flooding datasets in Illinois."
    assert strip_tool_markup(Q1 + "\n\nAbout 200 km.") == "About 200 km."
    only = sanitize_answer_links(Q1)
    assert "｜" not in only and "geocode_places" in only and "not available" in only
    assert "｜" not in sanitize_answer_links(V3)


def _single(replies, tools=()):
    turn = plugins.TurnContext(peer="analyze", thread_id="t", handles={"single_loop": True})
    return OwnPeerSession(ToolAwareFake(messages=iter(replies)), list(tools), "test", "t-markup",
                          step_context=turn)


def test_the_loop_is_told_once_that_nothing_ran_and_the_tool_is_not_there(events):
    session = _single([AIMessage(content=Q1),
                       AIMessage(content="Geocoding is switched off, so from memory: about 200 km."),
                       AIMessage(content="never")])
    run, _, _ = _in_turn(lambda: session.run("how far is Chicago from Urbana?"))
    assert run.answer.startswith("Geocoding is switched off") and session.steps == 2
    told = [m.content for m in run.resp["messages"] if isinstance(m, HumanMessage)][-1]
    assert "written as text" in told and "No tool named geocode_places" in told
    assert [n for n, _ in events if n == "tool_call_as_text"] == ["tool_call_as_text"]


def test_a_bound_tool_written_as_text_is_told_to_call_it(events):
    session = _single([AIMessage(content=Q1.replace("geocode_places", "geocode")),
                       AIMessage(content="About 200 km."), AIMessage(content="never")],
                      tools=CHECK_TOOLS)
    run, _, _ = _in_turn(lambda: session.run("q"))
    told = [m.content for m in run.resp["messages"] if isinstance(m, HumanMessage)][-1]
    assert "through the tool interface" in told and run.answer == "About 200 km."


def test_markup_after_a_promise_is_caught_by_this_check_first(events):
    session = _single([AIMessage(content=Q2), AIMessage(content="I cannot search the web here."),
                       AIMessage(content="never")])
    run, _, _ = _in_turn(lambda: session.run("q"))
    assert run.answer == "I cannot search the web here."
    assert [n for n, _ in events if n in ("tool_call_as_text", "promise_without_action")] == \
        ["tool_call_as_text"]
