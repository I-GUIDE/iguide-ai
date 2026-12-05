"""Subagents (architecture stage 120).

Under test: the plugin is off by default, binds at depth 0 when switched on, and never at depth 1;
a child's tools are the parent's, filtered to its definition, never including the tools no child
may have; a child runs to a report on the turn's own model, with its tool calls recorded in the
turn's log (so the ledger and the memo see them); the per-turn cap and an unknown definition are
refused with the reason; a child's failure is a result, not the end of the turn.
"""
from __future__ import annotations

import json

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from agent_runtime import plugins, subagents, turn_log


class ToolAwareFake(GenericFakeChatModel):
    model_name: str = "deepseek-v4-flash"

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ANN003
        return self


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(subagents.ENV, "1")


def ctx(**kw):
    return plugins.TurnContext(peer="analyze", thread_id="conv-1", unified=True, **kw)


def names(tools):
    return [t.name for t in tools]


def test_off_by_default_on_when_switched_and_never_at_depth_one(monkeypatch):
    reg = plugins.registry()
    monkeypatch.delenv(subagents.ENV, raising=False)
    assert subagents.TOOL not in names(reg.resolve_tools(ctx()))
    monkeypatch.setenv(subagents.ENV, "1")
    assert subagents.TOOL in names(reg.resolve_tools(ctx()))
    assert subagents.TOOL not in names(reg.resolve_tools(ctx(depth=1))), "no recursion"
    assert not turn_log.is_idempotent(subagents.TOOL)


def test_a_childs_tools_are_the_parents_filtered_and_never_the_forbidden_ones(on, monkeypatch):
    monkeypatch.setenv("AGENT_ASK_USER", "1")
    parent = ctx()
    parent_names = set(names(plugins.registry().resolve_tools(parent)))
    child = set(names(subagents.child_tools(parent, subagents.DEFINITIONS["reader"])))
    assert child and child <= parent_names
    assert child <= set(subagents.DEFINITIONS["reader"]["tools"])
    assert not child & subagents.NEVER
    sneaky = {"tools": ["ask_user", "spawn_subagent", "add_map_layer", "agent_kb_search"]}
    assert set(names(subagents.child_tools(parent, sneaky))) == {"agent_kb_search"}


def test_a_child_runs_to_a_report_on_the_turns_model_and_its_calls_are_logged(on, monkeypatch):
    llm = ToolAwareFake(messages=iter([
        AIMessage(content="", tool_calls=[{"name": "agent_kb_search", "args": {"query": "moran"},
                                           "id": "c1"}]),
        AIMessage(content="Report: Moran's I is in esda; source block kb_1."),
    ]))
    parent = ctx()
    parent.handles["llm"] = llm
    log = turn_log.new_log()
    with turn_log.bind(log, "analyze", "Task: q"):
        out = subagents.run_child(parent, "reader", "Where is Moran's I implemented?")
    assert out["ok"] and out["report"].startswith("Report: Moran's I")
    assert out["tools_used"] == ["agent_kb_search"]
    calls = [e for e in log.events if e["kind"] == "tool_call"]
    assert [e.get("tool") for e in calls] == ["agent_kb_search"], "the child's call is in the turn's log"


def test_the_cap_and_an_unknown_definition_are_refused(on, monkeypatch):
    monkeypatch.setenv(subagents.PER_TURN_ENV, "1")
    parent = ctx()
    parent.handles["llm"] = ToolAwareFake(messages=iter([AIMessage(content="done")]))
    unknown = subagents.run_child(parent, "wizard", "x")
    assert unknown["ok"] is False and "reader" in unknown["agents"]
    assert subagents.run_child(parent, "reader", "")["error"] == "give the subagent a task"
    log = turn_log.new_log()
    with turn_log.bind(log, "analyze", "Task: q"):
        assert subagents.run_child(parent, "reader", "first")["ok"]
        second = subagents.run_child(parent, "reader", "second")
    assert second["ok"] is False and "limit" in second["error"]


def test_a_childs_failure_is_a_result(on, monkeypatch):
    parent = ctx()
    monkeypatch.setattr(subagents, "run_child", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("model down")))
    tool = subagents.make_subagent_tools(parent)[0]
    out = json.loads(tool.invoke({"agent": "reader", "task": "x"}))
    assert out["ok"] is False and "model down" in out["error"]


def test_a_before_tool_deny_holds_inside_a_child(on, monkeypatch):
    """plugin-system-plan.md, Subagents, "Done when": "a before_tool deny holds inside a subagent".
    A child's calls take run_tool_with_memo like the parent's, so a deployment's guard refuses them
    there too; the child gets the refusal as its result and the tool never runs (stage 245)."""
    from agent_runtime.plugins.host import DENY, Decision

    real = plugins.registry()
    guard = plugins.Plugin(
        id="no_kb_here", peers={"analyze", "code"}, order=2,
        before_tool=lambda call, ctx: (Decision(DENY, "the knowledge base is closed for this test")
                                       if call["name"] == "agent_kb_search" else None))
    reg = plugins.PluginRegistry([*real._plugins.values(), guard])
    monkeypatch.setattr(plugins, "registry", lambda: reg)
    llm = ToolAwareFake(messages=iter([
        AIMessage(content="", tool_calls=[{"name": "agent_kb_search", "args": {"query": "moran"},
                                           "id": "c1"}]),
        AIMessage(content="Report: the search was refused."),
    ]))
    parent = ctx()
    parent.handles["llm"] = llm
    log = turn_log.new_log()
    with turn_log.bind(log, "analyze", "Task: q"):
        out = subagents.run_child(parent, "reader", "Where is Moran's I implemented?")
    assert out["ok"] and out["report"] == "Report: the search was refused."
    results = [e for e in log.events if e["kind"] == "tool_result"]
    assert len(results) == 1 and results[0]["tool"] == "agent_kb_search" and results[0]["ok"] is False
    assert results[0]["content"].startswith("NOT RUN: the knowledge base is closed for this test")


def test_a_call_the_parent_already_made_is_answered_from_the_memo_in_a_child(on, monkeypatch):
    """plugin-system-plan.md, Subagents, "Done when": "... and a call the parent already made is
    answered from the memo". The parent's call and the child's share the turn's log, so the child's
    identical call is answered from the record and the tool runs once (stage 245)."""
    import agent_runtime.executor_factory as ef

    runs = []
    parent = ctx()
    tool = next(t for t in plugins.registry().resolve_tools(parent) if t.name == "agent_kb_search")
    monkeypatch.setattr(tool, "func", lambda *a, **k: runs.append(k or a) or json.dumps({"ok": True, "count": 0}))
    monkeypatch.setattr(subagents, "child_tools", lambda p, d: [tool])
    log = turn_log.new_log()
    with turn_log.bind(log, "analyze", "Task: q"):
        ef.run_tool_with_memo("agent_kb_search", {"query": "moran"}, "p1",
                              lambda: tool.invoke({"query": "moran"}))
        assert len(runs) == 1
        llm = ToolAwareFake(messages=iter([
            AIMessage(content="", tool_calls=[{"name": "agent_kb_search", "args": {"query": "moran"},
                                               "id": "c1"}]),
            AIMessage(content="Report: nothing new."),
        ]))
        parent.handles["llm"] = llm
        out = subagents.run_child(parent, "reader", "Where is Moran's I implemented?")
    assert out["ok"] and len(runs) == 1, "the child's identical call did not run again"
    results = [e for e in log.events if e["kind"] == "tool_result" and e.get("call_id") == "c1"]
    assert results and results[0].get("memo_of"), results


def test_a_childs_events_carry_its_own_agent_label(on, monkeypatch):
    """Stage 256: the child runs under the trace label ``subagent_<name>``, so its model calls'
    usage events can be told from the parent's ("fewer tokens in the main context")."""
    from types import SimpleNamespace

    from agent_runtime import code_loop, streaming_trace

    seen = []

    class FakeSession:
        steps = 1

        def run(self, brief):
            seen.append(streaming_trace.current_agent_role())
            return SimpleNamespace(resp={"messages": [AIMessage(content="Report: done.")]},
                                   artifacts={"tool_calls": []})

    monkeypatch.setattr(code_loop, "open_session", lambda **kw: FakeSession())
    out = subagents.run_child(ctx(), "reader", "Read it.")
    assert out["ok"] and seen == ["subagent_reader"]
    assert streaming_trace.current_agent_role() == "agent", "the label ends with the child"
