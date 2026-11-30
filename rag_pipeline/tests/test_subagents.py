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
