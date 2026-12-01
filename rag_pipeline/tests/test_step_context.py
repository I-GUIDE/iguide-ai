"""A plugin's text before each model step of the single loop (stage 140, the plan's mount point 1,
first half).

Under test: with no plugin using it nothing is added and the model is sent what it was; a plugin's
text is appended as a marked message, sent, stored and logged, and not repeated while it is
unchanged; the plugin sees the step and the run's calls; its gate, the caller's switch and a raise
each leave the step alone; only a session given the turn asks (the single loop, not the frozen
peers or a subagent); compaction keeps such a message inside its turn.
"""
from __future__ import annotations

import json
from typing import Any, List

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.messages.utils import convert_to_openai_messages
from langchain_core.tools import tool

from agent_runtime import code_loop, conversation_log as clog, plugin_prefs, plugins, turn_log
from agent_runtime.code_loop import STEP_CONTEXT_KEY, OwnPeerSession
from agent_runtime.plugins import Plugin, PluginRegistry, TurnContext
from agent_runtime.plugins.manifest import BOTH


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
    return json.dumps({"ok": n >= 0, "n": n})


def _call(n, i):
    return {"name": "count", "args": {"n": n}, "id": f"call_{i}", "type": "tool_call"}


SCRIPT = lambda: [AIMessage(content="", tool_calls=[_call(1, 1)]),            # noqa: E731
                  AIMessage(content="", tool_calls=[_call(-1, 2)]),
                  AIMessage(content="done")]


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    Fake.seen = []
    code_loop.THREADS.clear()
    code_loop.COMPACTIONS.clear()
    clog.forget_cache()
    yield
    code_loop.THREADS.clear()


def _use(monkeypatch, *plugin_list):
    reg = PluginRegistry(list(plugin_list))
    monkeypatch.setattr(plugins, "registry", lambda: reg)
    return reg


def _run(turn=None, thread="conv::single", script=None):
    session = OwnPeerSession(Fake(messages=iter(script or SCRIPT())), [count], "SYSTEM", thread,
                             step_context=turn)
    with turn_log.bind(turn_log.new_log(), "analyze", None):
        run = session.run("count things")
    return run, session


def _turn():
    return TurnContext(peer="analyze", thread_id="conv")


def _marked(messages):
    return [m for m in messages if isinstance(m, HumanMessage)
            and (m.additional_kwargs or {}).get(STEP_CONTEXT_KEY)]


def test_with_no_plugin_using_it_the_model_is_sent_what_it_was(monkeypatch):
    _use(monkeypatch, Plugin(id="toolset", peers=BOTH, order=1, tools=lambda ctx: []))
    _run()
    without = [convert_to_openai_messages(r) for r in Fake.seen]
    Fake.seen = []
    code_loop.THREADS.clear()
    _run(_turn())
    assert [convert_to_openai_messages(r) for r in Fake.seen] == without
    assert _marked(code_loop.THREADS.get("conv::single")) == []


def test_a_plugins_text_is_sent_stored_and_not_repeated_while_unchanged(monkeypatch):
    _use(monkeypatch, Plugin(id="clock", peers=BOTH, order=1,
                             step_context=lambda ctx: "It is 2026-12-01, 14:05 UTC."))
    run, _ = _run(_turn())
    assert run.answer == "done"
    # Asked before each of the three steps; added once, before the first, since it never changed.
    stored = _marked(code_loop.THREADS.get("conv::single"))
    assert [m.content for m in stored] == ["[Context from the clock plugin, for this step]\nIt is 2026-12-01, 14:05 UTC."]
    assert stored[0].additional_kwargs == {STEP_CONTEXT_KEY: "clock"}
    first = convert_to_openai_messages(Fake.seen[0])
    assert first[-1] == {"role": "user", "content": stored[0].content} and first[-2]["content"] == "count things"
    # ... and every later request starts with the earlier one: the cached prefix does not move.
    for prev, cur in zip(Fake.seen, Fake.seen[1:]):
        assert convert_to_openai_messages(cur)[:len(prev)] == convert_to_openai_messages(prev)


def test_a_changed_text_is_added_after_the_results_it_follows(monkeypatch):
    seen_ctx = []

    def note(ctx):
        seen_ctx.append((ctx.handles["step"], [dict(c) for c in ctx.handles["calls"]]))
        failed = [c for c in ctx.handles["calls"] if c["ok"] is False]
        return f"{len(failed)} call(s) failed so far." if ctx.handles["calls"] else None

    _use(monkeypatch, Plugin(id="tally", peers=BOTH, order=1, step_context=note))
    _run(_turn())
    assert seen_ctx == [
        (1, []),
        (2, [{"name": "count", "args": {"n": 1}, "ok": True}]),
        (3, [{"name": "count", "args": {"n": 1}, "ok": True}, {"name": "count", "args": {"n": -1}, "ok": True}]),
    ]
    stored = code_loop.THREADS.get("conv::single")
    notes = _marked(stored)
    assert [m.content.split("\n")[1] for m in notes] == ["0 call(s) failed so far."], \
        "unchanged at step 3, so added once"
    # It follows the tool result it describes, and the request is a valid one.
    at = stored.index(notes[0])
    assert isinstance(stored[at - 1], ToolMessage)
    roles = [m["role"] for m in convert_to_openai_messages(Fake.seen[1])]
    assert roles[-3:] == ["assistant", "tool", "user"]


def test_ordering_two_plugins_and_a_cap_on_length(monkeypatch):
    _use(monkeypatch, Plugin(id="later", peers=BOTH, order=20, step_context=lambda ctx: "B"),
         Plugin(id="earlier", peers=BOTH, order=10, step_context=lambda ctx: "A" * 5000))
    _run(_turn())
    notes = _marked(code_loop.THREADS.get("conv::single"))
    assert [m.additional_kwargs[STEP_CONTEXT_KEY] for m in notes] == ["earlier", "later"]
    assert len(notes[0].content.split("\n", 1)[1]) == code_loop.STEP_CONTEXT_MAX_CHARS


def test_a_closed_gate_a_switched_off_plugin_and_a_raise_add_nothing(monkeypatch, caplog):
    def boom(ctx):
        raise RuntimeError("no")

    _use(monkeypatch,
         Plugin(id="closed", peers=BOTH, order=1, when=lambda ctx: False, step_context=lambda ctx: "X"),
         Plugin(id="switched", peers=BOTH, order=2, tools=lambda ctx: [], step_context=lambda ctx: "Y"),
         Plugin(id="broken", peers=BOTH, order=3, step_context=boom),
         Plugin(id="code_only", peers=frozenset({"code"}), order=4, step_context=lambda ctx: "Z"))
    monkeypatch.setattr(plugin_prefs, "off_for_turn", lambda: frozenset({"switched"}))
    run, _ = _run(_turn())
    assert run.answer == "done" and _marked(code_loop.THREADS.get("conv::single")) == []
    assert "plugin broken: step_context raised" in caplog.text


def test_only_a_session_given_the_turn_asks(monkeypatch):
    asked = []
    _use(monkeypatch, Plugin(id="clock", peers=BOTH, order=1,
                             step_context=lambda ctx: asked.append(1) or "now"))
    _run(None)          # the code peer under AGENT_CODE_LOOP=own, or a subagent: not given one
    assert asked == [] and _marked(code_loop.THREADS.get("conv::single")) == []


def test_the_single_loop_gives_its_session_the_turn(monkeypatch):
    from agent_runtime import single_loop

    opened = {}

    class Stop(Exception):
        pass

    def fake_open(**kw):
        opened.update(kw)
        raise Stop

    monkeypatch.setattr(code_loop, "open_session", fake_open)
    monkeypatch.setattr(plugins.registry(), "resolve_tools", lambda *a, **k: [])
    fn = single_loop.make_loop_fn(llm=object())
    with pytest.raises(Stop):
        fn("q", [], {"thread_id": "t"})
    assert isinstance(opened["step_context"], TurnContext) and opened["step_context"].peer == "analyze"


def test_the_note_is_in_the_conversation_log_and_comes_back_after_a_restart(monkeypatch):
    monkeypatch.setenv(clog.ENV, "1")
    _use(monkeypatch, Plugin(id="clock", peers=BOTH, order=1, step_context=lambda ctx: "now"))
    _run(_turn())
    code_loop.THREADS.clear()
    clog.forget_cache()
    back = code_loop.THREADS.get("conv::single")
    assert [m.additional_kwargs.get(STEP_CONTEXT_KEY) for m in _marked(back)] == ["clock"]


def test_compaction_keeps_a_note_inside_its_turn_and_never_reads_it_as_the_question():
    note = HumanMessage(content="[Context from the clock plugin, for this step]\nnow", id="n1",
                        additional_kwargs={STEP_CONTEXT_KEY: "clock"})
    history = [HumanMessage(content="question 1", id="h1"),
               AIMessage(content="", id="a1", tool_calls=[_call(1, 1)]),
               ToolMessage(content='{"ok": true}', tool_call_id="call_1", name="count", id="t1"),
               note,
               AIMessage(content="answer 1", id="a2"),
               HumanMessage(content="question 2", id="h2")]
    segments = code_loop._turn_segments(history)
    assert [[m.id for m in s] for s in segments] == [["h1", "a1", "t1", "n1", "a2"], ["h2"]]
    assert code_loop._digest_lines(segments[0])[0] == "- Asked: 'question 1'"
    assert code_loop._digest_lines([note, *history[1:5]])[0].startswith("  Ran:"), \
        "a turn whose only human message is a note has no question"
