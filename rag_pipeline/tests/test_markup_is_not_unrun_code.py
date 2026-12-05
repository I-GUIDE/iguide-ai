"""In the single loop, a fence of markup or prose is not unrun code (stage 262).

The code peer's in-loop check (stage 98) counts any fence as code, because that peer's deliverable
is code. The single loop runs the same check, and its deliverable is prose, layers and, on a
writing task, a snippet of HTML or a table. On the brand-guidelines task of stage 261 both arms ran
``execute_code`` on a static HTML snippet the user asked to be returned as it was, and led the
answer with a report of that run. The single loop now asks what the analyze peer always asked: a
fence that declares a programming language.
"""
from __future__ import annotations

from typing import Any, List

import pytest
from langchain_core.messages import AIMessage

from agent_runtime import code_loop, plugins, streaming_trace as st
from agent_runtime.code_loop import OwnPeerSession

from .test_code_loop import CHECK_TOOLS, EXEC_RUNS, ToolAwareFake, _call, _in_turn

HTML = ("Here is the snippet:\n```html\n<div style=\"color:#141413\">Hello</div>\n```\n")
TABLE = "Counts:\n```\nzone  n\nA     3\nB     5\n```\n"
PYTHON = "Here is the code:\n```python\nprint(6 * 7)\n```\nIt prints 42."


@pytest.fixture(autouse=True)
def _clean():
    code_loop.THREADS.clear()
    EXEC_RUNS["n"] = 0
    yield
    code_loop.THREADS.clear()


@pytest.fixture
def events(monkeypatch):
    seen: List[Any] = []
    monkeypatch.setattr(st, "emit_trace_event",
                        lambda name, data=None, **kw: seen.append((name, data or {})))
    return seen


def _session(replies, *, single: bool):
    handles = {"single_loop": True} if single else {}
    turn = plugins.TurnContext(peer="analyze", thread_id="t", handles=handles)
    return OwnPeerSession(ToolAwareFake(messages=iter(replies)), list(CHECK_TOOLS), "test",
                          "t-markup", step_context=turn)


def _fired(events):
    return [n for n, _ in events if n == "code_not_executed"]


@pytest.mark.parametrize("answer", [HTML, TABLE,
                                    "```json\n{\"a\": 1}\n```", "```markdown\n# Title\n```",
                                    "```css\n.a { color: red; }\n```"])
def test_a_markup_or_untagged_fence_in_the_single_loop_is_the_answer(events, answer):
    session = _session([AIMessage(content=answer), AIMessage(content="never")], single=True)
    run, _, _ = _in_turn(lambda: session.run("write an html snippet in the brand colours"))
    assert run.answer == answer.strip() and session.steps == 1
    assert _fired(events) == [] and EXEC_RUNS["n"] == 0


def test_unrun_python_in_the_single_loop_is_still_handed_back(events):
    replies = [AIMessage(content=PYTHON),
               AIMessage(content="", tool_calls=[_call("execute_code", {"code": "print(6*7)"}, 1)]),
               AIMessage(content="It ran and printed 42.")]
    session = _session(replies, single=True)
    run, _, _ = _in_turn(lambda: session.run("compute 6*7"))
    assert run.answer == "It ran and printed 42." and _fired(events) == ["code_not_executed"]


def test_the_code_peer_still_counts_any_fence(events):
    """The frozen peers keep stage 98's rule: the code peer's deliverable is code."""
    replies = [AIMessage(content=HTML),
               AIMessage(content="", tool_calls=[_call("execute_code", {"code": "x"}, 1)]),
               AIMessage(content="Ran it.")]
    session = _session(replies, single=False)
    run, _, _ = _in_turn(lambda: session.run("q"))
    assert _fired(events) == ["code_not_executed"]
