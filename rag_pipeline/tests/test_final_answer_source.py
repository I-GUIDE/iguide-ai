"""The answer is the model's last reply, never a tool's output or the user's own words (stage 258).

``extract_final_answer`` walked back over every message for the first one with text. A run that
ended on an empty reply (two empty re-asks used up, or a ``length`` finish with no text) then sent
the last tool result's JSON as the answer, or a check's observation, or the user's question, and
the single loop's answer writer, which takes over when the loop's answer is empty, never ran.
"""
from __future__ import annotations

from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from agent_runtime.runtime_utils import extract_final_answer


def _call(name: str = "zonal_stats", content: str = "") -> AIMessage:
    return AIMessage(content=content, tool_calls=[{"name": name, "args": {}, "id": "c1"}])


def test_an_empty_last_reply_is_no_answer_not_the_tool_result():
    messages = [HumanMessage("mean elevation of Champaign County?"), _call(),
                ToolMessage('{"rows": 48, "mean_m": 221.4}', tool_call_id="c1"), AIMessage("")]
    assert extract_final_answer({"messages": messages}) is None


def test_an_empty_last_reply_is_not_the_users_question():
    messages = [HumanMessage("what is the area of Urbana?"), AIMessage("")]
    assert extract_final_answer({"messages": messages}) is None


def test_an_empty_reply_after_a_check_observation_is_not_the_observation():
    messages = [HumanMessage("map it"), AIMessage("It is on the map."),
                HumanMessage("No layer was delivered this turn."), AIMessage("")]
    assert extract_final_answer({"messages": messages}) is None


def test_the_plan_on_a_tool_calling_step_is_not_an_answer():
    """A thread cut off after a call (Stop) ends on the call and its result."""
    messages = [HumanMessage("q"), _call(content="Let me compute the zonal mean first."),
                ToolMessage("{}", tool_call_id="c1")]
    assert extract_final_answer({"messages": messages}) is None


def test_an_earlier_turns_answer_is_not_this_turns():
    """The single loop reads the thread's whole history; an empty ending must not reach back."""
    messages = [HumanMessage("turn 1"), AIMessage("Turn one's answer."),
                HumanMessage("turn 2"), AIMessage("")]
    assert extract_final_answer({"messages": messages}) is None


def test_the_last_reply_is_the_answer():
    messages = [SystemMessage("s"), HumanMessage("q"), _call(),
                ToolMessage("{}", tool_call_id="c1"), AIMessage("  The mean is 221 m.  ")]
    assert extract_final_answer({"messages": messages}) == "The mean is 221 m."


def test_dict_messages_follow_the_same_rule():
    call = {"role": "assistant", "content": "Let me look.", "tool_calls": [{"id": "c1"}]}
    messages = [{"role": "user", "content": "q"}, call, {"role": "tool", "content": "{}"}]
    assert extract_final_answer({"messages": messages}) is None
    ended = messages + [{"role": "assistant", "content": "A."}]
    assert extract_final_answer({"messages": ended}) == "A."


def test_a_message_of_no_known_kind_still_counts():
    """Fakes and older callers pass bare objects with a ``content``; they read as before."""
    assert extract_final_answer({"messages": [SimpleNamespace(content="done")]}) == "done"


def test_final_answer_key_still_wins():
    assert extract_final_answer({"final_answer": "x", "messages": [AIMessage("")]}) == "x"
