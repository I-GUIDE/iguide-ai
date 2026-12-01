"""A plugin's note on a tool result (stage 144, the plan's mount point 4).

Under test: with no plugin noting, the model is sent what it was; a note is sent after the result,
marked as the plugin's, and never written into the result the history, the turn's log or the
checks read; a long result is cut and its note is not; a raise, a closed gate, a plugin switched
off and a session not given the turn add nothing; two plugins' notes come in binding order, each
capped; the note is in the conversation log and comes back after a restart.
"""
from __future__ import annotations

import json
from typing import Any, List

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.messages.utils import convert_to_openai_messages
from langchain_core.tools import tool

from agent_runtime import code_loop, conversation_log as clog, plugin_prefs, plugins, turn_log
from agent_runtime.code_loop import RESULT_NOTES_KEY, OwnPeerSession
from agent_runtime.plugins import Plugin, PluginRegistry, TurnContext
from agent_runtime.plugins.manifest import BOTH
from agent_runtime.runtime_utils import extract_search_artifacts

RESULT = {"ok": True, "n": 7}


class Fake(GenericFakeChatModel):
    model_name: str = "deepseek-v4-flash"
    seen: List[List[Any]] = []

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ANN003
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001
        Fake.seen.append(list(messages))
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


@tool
def count(n: int) -> str:
    """Counts."""
    return json.dumps(RESULT)


@tool
def long_report(n: int) -> str:
    """A long result."""
    return "x" * 50_000


def _script(name="count"):
    return [AIMessage(content="", tool_calls=[{"name": name, "args": {"n": 1}, "id": "call_1",
                                               "type": "tool_call"}]),
            AIMessage(content="done")]


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    Fake.seen = []
    code_loop.THREADS.clear()
    code_loop.COMPACTIONS.clear()
    code_loop.SPILLS.clear()
    clog.forget_cache()
    yield
    code_loop.THREADS.clear()


def _use(monkeypatch, *plugin_list):
    reg = PluginRegistry(list(plugin_list))
    monkeypatch.setattr(plugins, "registry", lambda: reg)
    return reg


def _noting(text, *, pid="hint", order=1, **kw):
    return Plugin(id=pid, peers=BOTH, order=order,
                  result_note=lambda call, result, ctx: text, **kw)


def _run(turn="give", tools=(count,), name="count", log=None):
    turn = TurnContext(peer="analyze", thread_id="conv") if turn == "give" else turn
    session = OwnPeerSession(Fake(messages=iter(_script(name))), list(tools), "SYSTEM",
                             "conv::single", step_context=turn)
    log = log or turn_log.new_log()
    with turn_log.bind(log, "analyze", None):
        run = session.run("count things")
    return run, log


def _sent_result():
    """The tool result in the second request, as the model read it."""
    return [m for m in Fake.seen[1] if isinstance(m, ToolMessage)][-1].content


def test_with_no_plugin_noting_the_model_is_sent_what_it_was(monkeypatch):
    _use(monkeypatch, Plugin(id="toolset", peers=BOTH, order=1, tools=lambda ctx: []))
    _run()
    assert _sent_result() == json.dumps(RESULT)


def test_a_note_is_sent_after_the_result_and_never_written_into_it(monkeypatch):
    _use(monkeypatch, _noting("This tool counts to seven."))
    run, log = _run()
    sent = _sent_result()
    assert sent.startswith(json.dumps(RESULT))
    assert sent.endswith("[Note from the hint plugin, not part of the tool's result]\n"
                         "This tool counts to seven.")
    # The record, the turn's log and what the checks read hold the tool's own text.
    stored = [m for m in code_loop.THREADS.get("conv::single") if isinstance(m, ToolMessage)][-1]
    assert stored.content == json.dumps(RESULT)
    assert stored.additional_kwargs[RESULT_NOTES_KEY] == [{"plugin": "hint",
                                                           "text": "This tool counts to seven."}]
    assert [e["content"] for e in log.results()] == [json.dumps(RESULT)]
    results = extract_search_artifacts(run.resp)["tool_results"]
    assert [r["content"] for r in results] == [json.dumps(RESULT)]
    # And what is sent is a valid request.
    assert convert_to_openai_messages(Fake.seen[1])[-1]["role"] == "tool"


def test_a_long_result_is_cut_and_its_note_is_not(monkeypatch):
    _use(monkeypatch, _noting("Read the saved file for the middle."))
    _run(tools=(long_report,), name="long_report")
    sent = _sent_result()
    assert len(sent) < 50_000
    assert sent.endswith("Read the saved file for the middle.")


@pytest.mark.parametrize("make", [
    lambda: Plugin(id="hint", peers=BOTH, order=1,
                   result_note=lambda call, result, ctx: 1 / 0),
    lambda: _noting("x", when=lambda ctx: False),
    lambda: Plugin(id="hint", peers=frozenset({"code"}), order=1,
                   result_note=lambda call, result, ctx: "x"),
], ids=["raises", "gate-closed", "another-loop"])
def test_cases_that_add_nothing(monkeypatch, make):
    _use(monkeypatch, make())
    _run()
    assert _sent_result() == json.dumps(RESULT)


def test_a_plugin_the_caller_switched_off_adds_nothing(monkeypatch):
    _use(monkeypatch, _noting("x"))
    monkeypatch.setattr(plugin_prefs, "off_for_turn", lambda: frozenset({"hint"}))
    _run()
    assert _sent_result() == json.dumps(RESULT)


def test_a_session_not_given_the_turn_does_not_ask(monkeypatch):
    _use(monkeypatch, _noting("x"))
    _run(turn=None)
    assert _sent_result() == json.dumps(RESULT)


def test_notes_come_in_binding_order_and_each_is_capped(monkeypatch):
    _use(monkeypatch, _noting("second", pid="later", order=5),
         _noting("y" * 5000, pid="first", order=1))
    _run()
    sent = _sent_result()
    assert sent.index("the first plugin") < sent.index("the later plugin")
    assert "y" * code_loop.RESULT_NOTE_MAX_CHARS in sent
    assert "y" * (code_loop.RESULT_NOTE_MAX_CHARS + 1) not in sent


def test_the_note_is_in_the_conversation_log_and_comes_back_after_a_restart(monkeypatch):
    monkeypatch.setenv(clog.ENV, "1")
    _use(monkeypatch, _noting("kept"))
    _run()
    code_loop.THREADS.clear()
    clog.forget_cache()
    back = [m for m in code_loop.THREADS.get("conv::single") if isinstance(m, ToolMessage)][-1]
    assert back.content == json.dumps(RESULT)
    assert back.additional_kwargs[RESULT_NOTES_KEY] == [{"plugin": "hint", "text": "kept"}]
