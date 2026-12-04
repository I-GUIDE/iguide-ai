"""The prototype's all-off probe at ed25115 (stage 206): two answers that still reached the user.

Measured by the prototype server session (deepseek-v4-flash, single loop, 36 switchable plugins
off, loopback local mode):

- Q1 (distance) answered "I'll compute the distance… Let me geocode both cities first, then
  calculate the distance." followed by `<analysis_agent:geocode_places> {"places": [...]}
  </analysis_agent:geocode_places>`. A third markup shape from the same model; stage 203 read
  only DSML and V3, so neither check fired.
- Q3 (slope): stage 201's check fired, and the retry promised again: "You're right — I need to
  actually call the tools. Let me start by geocoding Urbana… I'll geocode Urbana, Illinois to get
  its coordinates for the slope analysis." That shipped, since the check hands back once.

The first is read now. The second gets a marked correction on the delivered answer, beside the
other deterministic corrections, rather than a second retry the model has shown it will not
take."""
from __future__ import annotations

from typing import Any, List

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from agent_runtime import code_loop, plugin_prefs, streaming_trace as st
from agent_runtime.runtime_utils import sanitize_answer_links, strip_tool_markup, tool_markup_names
from agent_runtime.supervisor import graph as g

from .test_code_loop import _in_turn
from .test_tool_call_as_text import _single

Q1 = ("I'll compute the distance between Chicago and Urbana. Let me geocode both cities first, "
      "then calculate the distance.\n"
      '<analysis_agent:geocode_places> {"places": ["Chicago, Illinois", "Urbana, Illinois"]} '
      "</analysis_agent:geocode_places>")
Q3_RETRY = ("You're right — I need to actually call the tools. Let me start by geocoding Urbana to "
            "find its location. I'll geocode Urbana, Illinois to get its coordinates for the slope "
            "analysis.")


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


# --- the namespaced shape ---------------------------------------------------------------------


def test_the_namespaced_shape_is_read():
    assert tool_markup_names(Q1) == ["geocode_places"]
    assert strip_tool_markup(Q1) == ("I'll compute the distance between Chicago and Urbana. Let "
                                     "me geocode both cities first, then calculate the distance.")


def test_unclosed_and_alone_it_becomes_one_plain_sentence():
    only = sanitize_answer_links('<analysis_agent:dem_for_region> {"area": "Urbana"}')
    assert only == "I tried to use dem_for_region, which is not available in this turn, so nothing was run."


@pytest.mark.parametrize("text", [
    "In XSD, declare it with <xs:element name=\"a\"/> and close the schema.",
    "The meeting is at 10:30 <b>sharp</b>.",
    "Namespaces look like <gml:Point> in GML, followed by coordinates.",
])
def test_a_namespaced_tag_in_prose_is_left_alone(text):
    assert tool_markup_names(text) == [] and strip_tool_markup(text) == text


def test_the_loop_catches_it(events):
    session = _single([AIMessage(content=Q1),
                       AIMessage(content="Geocoding is switched off, so from memory: about 200 km."),
                       AIMessage(content="never")])
    run, _, _ = _in_turn(lambda: session.run("how far is Chicago from Urbana?"))
    assert run.answer.startswith("Geocoding is switched off")
    told = [m.content for m in run.resp["messages"] if isinstance(m, HumanMessage)][-1]
    assert "No tool named geocode_places" in told
    assert [n for n, _ in events if n in ("tool_call_as_text", "promise_without_action")] == \
        ["tool_call_as_text"]


# --- a promise that survives the retry ----------------------------------------------------------


def test_a_promise_after_the_retry_still_ends_the_run(events):
    """The loop hands back once; the second promise is the run's answer (stage 201)."""
    session = _single([AIMessage(content="Let me compute the slope."),
                       AIMessage(content=Q3_RETRY), AIMessage(content="never")])
    run, _, _ = _in_turn(lambda: session.run("slope of Urbana?"))
    assert run.answer == Q3_RETRY and session.steps == 2


def test_the_delivered_answer_says_nothing_was_run(monkeypatch):
    monkeypatch.setattr(plugin_prefs, "switched_off_for_turn", lambda: frozenset())
    out = g._correct_artifact_claims(Q3_RETRY, {"tool_calls": [], "tool_results": []})
    assert out.startswith(Q3_RETRY)
    assert g.UNKEPT_PROMISE_CORRECTION in out
    assert g.UNKEPT_PROMISE_SWITCHED_OFF.strip() not in out


def test_with_tools_switched_off_it_says_where(monkeypatch):
    monkeypatch.setattr(plugin_prefs, "switched_off_for_turn", lambda: frozenset({"geocode"}))
    out = g._correct_artifact_claims(Q3_RETRY, {"tool_calls": []})
    assert g.UNKEPT_PROMISE_SWITCHED_OFF.strip() in out


def test_a_turn_that_called_a_tool_is_not_corrected():
    ctx = {"tool_calls": [{"name": "geocode_places", "args": {}}]}
    assert g._correct_artifact_claims(Q3_RETRY, ctx) == Q3_RETRY


@pytest.mark.parametrize("answer", [
    "Urbana is mostly flat, with slopes under 2%. Let me know if you want a slope map.",
    "Chicago to Urbana is about 200 km by road.",
    "I can compute a slope map if you switch the terrain tools on.",
])
def test_an_answer_is_not_corrected(answer):
    assert g._correct_artifact_claims(answer, {"tool_calls": []}) == answer


def test_the_correction_reaches_the_verdict():
    body, notes = g._artifact_corrections(Q3_RETRY, {"tool_calls": []})
    assert body == Q3_RETRY and any(g.UNKEPT_PROMISE_CORRECTION in n for n in notes)
