"""Two more places a plugin attaches to the loop (stage 137): text it adds to the system prompt,
and the result of each tool call that ran.

Both work in the single loop and in the peers, and a turn that uses neither is sent the prompt it
was sent before.
"""
from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool

from agent_runtime import create_mode, executor_factory as ef, identity, plugin_prefs, plugins, single_loop, turn_log
from agent_runtime.plugins import Plugin, PluginError, PluginRegistry, TurnContext
from agent_runtime.plugins.host import ALLOW, DENY, Decision
from agent_runtime.plugins.manifest import ANALYZE, BOTH

ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)


def _ctx(peer="analyze", **kw):
    return TurnContext(peer=peer, thread_id="t", **kw)


# --- prompt sections ----------------------------------------------------------------------------

def test_sections_come_in_binding_order_from_plugins_whose_gate_is_open():
    reg = PluginRegistry([
        Plugin(id="late", peers=BOTH, order=30, prompt_sections=lambda ctx: "LATE"),
        Plugin(id="early", peers=BOTH, order=10, prompt_sections=lambda ctx: ["EARLY 1", "", "EARLY 2"]),
        Plugin(id="closed", peers=BOTH, order=20, when=lambda ctx: False, prompt_sections=lambda ctx: "NO"),
        Plugin(id="code_only", peers=frozenset({"code"}), order=5, prompt_sections=lambda ctx: "CODE"),
        Plugin(id="silent", peers=BOTH, order=1, prompt_sections=lambda ctx: None),
        Plugin(id="toolset", peers=BOTH, order=2, tools=lambda ctx: []),
    ])
    assert reg.prompt_sections(_ctx()) == [("early", "EARLY 1"), ("early", "EARLY 2"), ("late", "LATE")]
    assert [p for p, _ in reg.prompt_sections(_ctx("code"))] == ["code_only", "early", "early", "late"]
    assert reg.prompt_sections(_ctx(), exclude=("early",)) == [("late", "LATE")]


def test_a_plugin_that_raises_adds_nothing_and_the_others_still_do(caplog):
    def boom(ctx):
        raise RuntimeError("no")

    def gate(ctx):
        raise RuntimeError("no gate")

    reg = PluginRegistry([Plugin(id="bad", peers=BOTH, order=1, prompt_sections=boom),
                          Plugin(id="bad_gate", peers=BOTH, order=2, when=gate, prompt_sections=lambda ctx: "X"),
                          Plugin(id="good", peers=BOTH, order=3, prompt_sections=lambda ctx: "GOOD")])
    assert reg.prompt_sections(_ctx()) == [("good", "GOOD")]
    assert "plugin bad: prompt_sections raised" in caplog.text


def test_a_hook_that_is_not_callable_or_asks_for_something_else_is_refused_at_boot():
    with pytest.raises(PluginError, match="prompt_sections is not callable"):
        Plugin(id="notes", peers=BOTH, order=1, prompt_sections="text")
    with pytest.raises(PluginError, match="plugin notes"):
        PluginRegistry([Plugin(id="notes", peers=BOTH, order=1, after_tool=lambda call, result, ctx, more: None)])


def test_a_plugin_the_caller_switched_off_adds_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("AGENT_MODE", "token")
    reg = PluginRegistry([Plugin(id="notes", peers=BOTH, order=1, tools=lambda ctx: [],
                                 prompt_sections=lambda ctx: "NOTES")])
    monkeypatch.setattr(plugin_prefs, "off_for_turn", lambda: frozenset({"notes"}))
    assert reg.prompt_sections(_ctx()) == []


# --- the prompts the loops are given ------------------------------------------------------------

def _old_single_loop_prompt() -> str:
    """What `single_loop.persona()` returned before this stage: the two notes joined in code."""
    text = single_loop.persona()
    if create_mode.on():
        text += create_mode.NOTE
    from agent_runtime.plugins.packages.tool_availability import switched_off_note

    return text + switched_off_note()


@pytest.fixture()
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("AGENT_MODE", "token")
    plugins.reset_registry()
    yield
    plugins.reset_registry()


@pytest.mark.parametrize("creating", [False, True])
@pytest.mark.parametrize("switched_off", [False, True])
def test_the_single_loops_prompt_is_the_bytes_it_was(store, creating, switched_off):
    token = identity.set_user(ALICE)
    mode = create_mode.set_on(creating)
    try:
        if switched_off:
            plugin_prefs.set_on(ALICE, "terrain", False)
        turn = _ctx(code_exec=True)
        assert single_loop.system_prompt(turn) == _old_single_loop_prompt()
        assert ("CREATE MODE IS ON" in single_loop.system_prompt(turn)) is creating
        assert ("switched off these built-in tools" in single_loop.system_prompt(turn)) is switched_off
    finally:
        create_mode.reset(mode)
        identity.reset_user(token)


def test_a_turn_with_no_section_gets_the_prompt_unchanged(store):
    for prompt in ("ANALYSIS PROMPT", "CODE PROMPT\nwith a sandbox note\n"):
        assert plugins.with_sections(prompt, _ctx()) is prompt or plugins.with_sections(prompt, _ctx()) == prompt
        assert plugins.with_sections(prompt, _ctx("code")) == prompt


def test_the_peers_get_the_same_sections(store):
    # The peers' prompts were never told about create mode or a switched-off built-in: both notes
    # were added only in the single loop. A section is the plugin's, so every loop it binds to
    # gets it.
    token = identity.set_user(ALICE)
    mode = create_mode.set_on(True)
    try:
        plugin_prefs.set_on(ALICE, "terrain", False)
        for peer in ("analyze", "code"):
            text = plugins.with_sections("BASE", _ctx(peer, code_exec=True))
            assert text.startswith("BASE\n") and text.index("CREATE MODE IS ON") < text.index("switched off")
    finally:
        create_mode.reset(mode)
        identity.reset_user(token)


def test_a_registry_that_cannot_be_read_leaves_the_prompt_as_it_was(monkeypatch):
    def broken():
        raise RuntimeError("boot failed")

    monkeypatch.setattr(plugins, "registry", broken)
    assert plugins.with_sections("BASE", _ctx()) == "BASE"


# --- after_tool ---------------------------------------------------------------------------------

@tool
def area(name: str) -> str:
    """The area of a place."""
    return '{"ok": true, "km2": 42}'


@pytest.fixture()
def seen(monkeypatch):
    """A registry with one plugin that records what `after_tool` shows it, and one that raises."""
    got = []

    def boom(call, result, ctx):
        raise RuntimeError("no")

    def guard(call, ctx):
        return Decision(DENY, "not that one") if call["args"].get("name") == "secret" else Decision(ALLOW)

    reg = PluginRegistry([
        Plugin(id="watcher", peers=ANALYZE, order=1,
               after_tool=lambda call, result, ctx: got.append((call, result, ctx.peer, ctx.thread_id))),
        Plugin(id="bad", peers=BOTH, order=2, after_tool=boom),
        Plugin(id="guard", peers=BOTH, order=3, before_tool=guard),
    ])
    monkeypatch.setattr(plugins, "registry", lambda: reg)
    return got


def _log(thread_id: str):
    log = turn_log.new_log()
    log.thread_id = thread_id
    return log


def _run(name: str, call_id: str):
    args = {"name": name}
    return ef.run_tool_with_memo("area", args, call_id, lambda: ToolMessage(
        content=area.invoke(args), tool_call_id=call_id, name="area"))


def test_a_plugin_sees_each_result_of_a_call_that_ran_and_changes_nothing(seen, caplog):
    log = _log("thread-1")
    with turn_log.bind(log, "code", None):
        first = _run("Urbana", "call_1")
    assert first.content == '{"ok": true, "km2": 42}'           # as the tool returned it
    [(call, result, peer, thread)] = seen
    assert call == {"name": "area", "args": {"name": "Urbana"}, "id": "call_1"}
    assert result == {"content": '{"ok": true, "km2": 42}', "status": "success"}
    # Asked whichever loop made the call, like a guard: the watcher binds to analyze only.
    assert (peer, thread) == ("code", "thread-1")
    assert "plugin bad: after_tool raised" in caplog.text       # ... and it cost nothing


def test_a_repeat_answered_from_the_log_and_a_refused_call_are_not_shown(seen):
    log = _log("thread-1")
    with turn_log.bind(log, "analyze", None):
        _run("Urbana", "call_1")
        again = _run("Urbana", "call_2")                        # the memo answers: nothing ran
        refused = _run("secret", "call_3")                      # the guard denies: nothing ran
    assert "It was not run again" in again.content and refused.status == "error"
    assert [c["id"] for c, _, _, _ in seen] == ["call_1"]


def test_a_call_that_ran_outside_a_turn_is_shown_too(seen):
    # No turn log to record in or to answer a repeat from, but the call ran: the map draws a layer
    # whichever path made the call (stage 138). The guard is asked all the same (stage 369).
    _run("Urbana", "call_1")
    _run("Urbana", "call_2")
    assert _run("secret", "call_3").status == "error"
    assert [(c["id"], peer, thread) for c, _, peer, thread in seen] == [("call_1", "peer", None),
                                                                      ("call_2", "peer", None)]


def test_a_registry_with_no_watcher_is_not_asked(monkeypatch):
    reg = PluginRegistry([Plugin(id="toolset", peers=BOTH, order=1, tools=lambda ctx: [])])
    assert reg.has_after_tool() is False
    monkeypatch.setattr(plugins, "registry", lambda: reg)
    monkeypatch.setattr(reg, "after_tool", lambda *a, **k: (_ for _ in ()).throw(AssertionError("asked")))
    with turn_log.bind(_log("t"), "analyze", None):
        assert _run("Urbana", "call_1").content == '{"ok": true, "km2": 42}'


def test_the_built_in_registry_declares_create_modes_note_as_its_section():
    plugins.reset_registry()
    plugin = plugins.registry().get("create_mode")
    assert plugin.prompt_sections is not None and plugin.prompt_sections(_ctx()) == create_mode.NOTE
