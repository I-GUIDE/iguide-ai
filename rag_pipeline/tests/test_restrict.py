"""A plugin leaves tools out of a turn (stage 143, the plan's mount point 5).

Under test: with no plugin restricting, the list is what was resolved; a plugin removes only names
in the list and cannot add; a later plugin sees what an earlier one left; a raise, a closed gate
and a plugin switched off remove nothing; what went is recorded with the plugin that removed it;
the single loop binds the restricted list and builds its prompt after restricting, so a plugin's
section can say what went.
"""
from __future__ import annotations

import pytest
from langchain_core.tools import tool

from agent_runtime import code_loop, plugin_prefs, plugins
from agent_runtime.plugins import Plugin, PluginRegistry, TurnContext
from agent_runtime.plugins.manifest import BOTH


@tool
def alpha() -> str:
    """A."""
    return "a"


@tool
def beta() -> str:
    """B."""
    return "b"


@tool
def gamma() -> str:
    """C."""
    return "c"


TOOLS = [alpha, beta, gamma]


def _names(tools):
    return [t.name for t in tools]


def _turn():
    return TurnContext(peer="analyze", thread_id="conv")


def _restricting(drop, *, pid="narrow", order=1, seen=None, **kw):
    def hook(ctx, names):
        if seen is not None:
            seen.append(list(names))
        return drop
    return Plugin(id=pid, peers=BOTH, order=order, restrict=hook, **kw)


def test_with_no_plugin_restricting_the_list_is_what_was_resolved():
    reg = PluginRegistry([Plugin(id="toolset", peers=BOTH, order=1, tools=lambda ctx: TOOLS)])
    turn = _turn()
    assert reg.restrict(TOOLS, turn) == TOOLS
    assert "restricted" not in turn.handles


def test_a_plugin_removes_only_names_in_the_list_and_cannot_add():
    reg = PluginRegistry([_restricting(["beta", "delta", "not a tool"])])
    turn = _turn()
    kept = reg.restrict(TOOLS, turn)
    assert _names(kept) == ["alpha", "gamma"]
    assert turn.handles["restricted"] == {"beta": "narrow"}


def test_a_later_plugin_sees_what_an_earlier_one_left():
    seen = []
    reg = PluginRegistry([_restricting(["alpha"], pid="first", order=1),
                          _restricting("gamma", pid="second", order=2, seen=seen)])
    turn = _turn()
    assert _names(reg.restrict(TOOLS, turn)) == ["beta"]
    assert seen == [["beta", "gamma"]]
    assert turn.handles["restricted"] == {"alpha": "first", "gamma": "second"}


@pytest.mark.parametrize("make", [
    lambda: Plugin(id="narrow", peers=BOTH, order=1, restrict=lambda ctx, names: 1 / 0),
    lambda: _restricting(["alpha"], when=lambda ctx: False),
    lambda: Plugin(id="narrow", peers=frozenset({"code"}), order=1,
                   restrict=lambda ctx, names: ["alpha"]),
], ids=["raises", "gate-closed", "another-loop"])
def test_cases_that_remove_nothing(make):
    reg = PluginRegistry([make()])
    assert reg.restrict(TOOLS, _turn()) == TOOLS


def test_a_plugin_the_caller_switched_off_removes_nothing(monkeypatch):
    monkeypatch.setattr(plugin_prefs, "off_for_turn", lambda: frozenset({"narrow"}))
    reg = PluginRegistry([_restricting(["alpha"])])
    assert reg.restrict(TOOLS, _turn()) == TOOLS


def test_the_single_loop_binds_the_restricted_list_and_prompts_after_it(monkeypatch):
    from agent_runtime import single_loop

    def section(ctx):
        gone = sorted((ctx.handles.get("restricted") or {}))
        return f"Left out: {', '.join(gone)}" if gone else None

    reg = PluginRegistry([
        Plugin(id="toolset", peers=BOTH, order=1, tools=lambda ctx: TOOLS),
        Plugin(id="narrow", peers=BOTH, order=2, restrict=lambda ctx, names: ["beta"],
               prompt_sections=section),
    ])
    monkeypatch.setattr(plugins, "registry", lambda: reg)
    opened = {}

    class Stop(Exception):
        pass

    def fake_open(**kw):
        opened.update(kw)
        raise Stop

    monkeypatch.setattr(code_loop, "open_session", fake_open)
    fn = single_loop.make_loop_fn(llm=object())
    with pytest.raises(Stop):
        fn("q", [], {"thread_id": "t"})
    assert _names(opened["tools"]) == ["alpha", "gamma"]
    assert "Left out: beta" in opened["system_prompt_override"]
