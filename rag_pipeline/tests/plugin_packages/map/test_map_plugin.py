"""The map plugin: a tool result's layers are drawn, and a ``map_action`` is applied, by a plugin
and not by the trace callback (stage 138)."""
from __future__ import annotations

import json

import pytest

from agent_runtime import client_profile, executor_factory as ef, map_control, plugins, streaming_trace as st, turn_log
from agent_runtime.plugins import Plugin, PluginError, PluginRegistry
from agent_runtime.plugins.manifest import BOTH
from agent_runtime.plugins.packages import map as map_plugin

LAYER = {"id": "agent-schools", "label": "Schools", "source": "analysis", "render": "points",
         "url": "/agent/files/file_0123456789ab/download"}
RESULT = json.dumps({"ok": True, "file_id": "file_0123456789ab", "map_layer": LAYER})
# The id is the delivery boundary's to give (one layer per source file), not the tool's.
LAYER_ID = "agent-file_0123456789ab"


@pytest.fixture(autouse=True)
def _fresh_registry():
    plugins.reset_registry()
    yield
    plugins.reset_registry()


def _events(run, *, agent_dev=False):
    seen = []
    with st.trace_context(lambda e: seen.append((e["event"], e["data"])), agent_dev=agent_dev):
        run()
    return seen


def _call(name="add_map_layer", result=RESULT, call_id="call_1"):
    return ef.run_tool_with_memo(name, {"file_id": "file_0123456789ab"}, call_id, lambda: result)


def test_the_package_is_a_loaded_plugin_that_declares_its_two_events():
    reg = plugins.registry()
    assert reg.get("map") is map_plugin.PLUGIN
    # The map's two events are its own. Other plugins may declare theirs (the notebook's, stage
    # NB1), so the registry's whole set is not the map's.
    assert {e: o for e, o in reg.event_owner.items() if o == "map"} == {"map_layer": "map", "map_action": "map"}
    assert {"map_layer", "map_action"} <= plugins.stream_events()
    # It binds no tool, so there is nothing for a user to switch off.
    from agent_runtime import plugin_prefs

    assert map_plugin.PLUGIN.tools is None and "map" not in plugin_prefs.switchable()


def test_a_results_layer_is_sent_whether_or_not_the_client_asked_for_the_detailed_trace():
    for dev in (False, True):
        sent = [(n, d) for n, d in _events(_call, agent_dev=dev) if n == "map_layer"]
        assert len(sent) == 1 and sent[0][1]["id"] == LAYER_ID and sent[0][1]["url"] == LAYER["url"]


def test_the_layer_joins_what_the_agent_is_told_is_on_the_map():
    token = map_control.set_state([{"id": "lyr_dem", "label": "Elevation", "kind": "raster", "visible": True}])
    try:
        _events(_call)
        assert [l["id"] for l in map_control.state()] == ["lyr_dem", LAYER_ID]
        hide = json.dumps(map_control.apply("hide", ["Schools"]))
        sent = [d for n, d in _events(lambda: _call("map_action", hide, "call_2")) if n == "map_action"]
        assert [(d["action"], d["ids"]) for d in sent] == [("hide", [LAYER_ID])]
    finally:
        map_control.reset_state(token)


def test_in_a_turn_a_repeat_answered_from_the_log_sends_no_second_layer():
    def turn():
        with turn_log.bind(turn_log.new_log(), "analyze", None):
            _call("admin_boundary", RESULT, "call_1")
            _call("admin_boundary", RESULT, "call_2")

    assert [n for n, _ in _events(turn) if n == "map_layer"] == ["map_layer"]


def test_a_chat_only_turn_is_sent_nothing():
    token = client_profile.set_chat_only(True)
    try:
        hide = json.dumps({"ok": True, "map_action": {"action": "hide", "ids": ["x"]}})
        seen = _events(_call) + _events(lambda: _call("map_action", hide, "call_2"))
    finally:
        client_profile.reset_chat_only(token)
    assert [n for n, _ in seen if n in ("map_layer", "map_action")] == []


def test_a_result_with_no_layer_sends_nothing_and_a_broken_one_costs_nothing():
    assert _events(lambda: _call("geocode_places", '{"ok": true, "results": []}')) == []
    assert _call("x_tool", "not json at all") == "not json at all"
    assert _call("x_tool", '{"ok": false, "error": "no"}') == '{"ok": false, "error": "no"}'


def test_with_the_plugin_left_out_no_layer_is_sent(monkeypatch):
    from agent_runtime.plugins.builtin import builtin_plugins
    from agent_runtime.plugins.packages import discover

    reg = PluginRegistry([*builtin_plugins(), *discover()], disabled=["map"])
    monkeypatch.setattr(plugins, "registry", lambda: reg)
    assert not plugins.stream_events() & {"map_layer", "map_action"}
    assert not st.is_status_tier_event("map_layer")
    assert _events(_call, agent_dev=True) == []
    # The map's tools are their own plugins and are still there.
    assert "map_delivery" in [p.id for p in reg.plugins()]


# --- declared events ----------------------------------------------------------------------------

def test_an_event_belongs_to_one_plugin_and_never_to_the_host():
    with pytest.raises(PluginError, match="both declare the stream event 'ping'"):
        PluginRegistry([Plugin(id="one", peers=BOTH, order=1, events={"ping"}),
                        Plugin(id="two", peers=BOTH, order=2, events={"ping"})])
    for name in ("completed", "error", "question", "tool_call", "answer"):
        with pytest.raises(PluginError, match="one of the host's own stream events"):
            PluginRegistry([Plugin(id="one", peers=BOTH, order=1, events={name})])
    with pytest.raises(PluginError, match="not a lowercase identifier"):
        Plugin(id="one", peers=BOTH, order=1, events={"Map-Layer"})


def test_the_server_forwards_a_declared_event_as_it_is_and_drops_an_undeclared_one(monkeypatch):
    import api.server as srv

    reg = PluginRegistry([Plugin(id="notes", peers=BOTH, order=1, events={"note_pinned"})])
    monkeypatch.setattr(plugins, "registry", lambda: reg)

    def fake_stream(**kwargs):
        yield {"event": "note_pinned", "data": {"id": "n1", "text": "keep this"}}
        yield {"event": "map_layer", "data": {"id": "agent-schools"}}       # nobody declares it here
        yield {"event": "response", "data": {"answer": "hi", "thread_id": "t"}}

    monkeypatch.setattr(srv, "stream_agent_chat_events", fake_stream)
    monkeypatch.delenv("AGENT_CHAT_API_KEY", raising=False)
    body = srv.app.test_client().post("/agent/chat/stream", json={"userQuery": "hi"}).get_data(as_text=True)
    assert 'event: note_pinned\ndata: {"id": "n1", "text": "keep this"}' in body
    assert "event: map_layer" not in body
    assert "event: result" in body


def test_the_server_forwards_the_maps_events_under_the_built_in_registry(monkeypatch):
    import api.server as srv

    def fake_stream(**kwargs):
        yield {"event": "map_layer", "data": dict(LAYER)}
        yield {"event": "map_action", "data": {"action": "hide", "ids": ["agent-schools"]}}
        yield {"event": "response", "data": {"answer": "hi", "thread_id": "t"}}

    monkeypatch.setattr(srv, "stream_agent_chat_events", fake_stream)
    monkeypatch.delenv("AGENT_CHAT_API_KEY", raising=False)
    body = srv.app.test_client().post("/agent/chat/stream", json={"userQuery": "hi"}).get_data(as_text=True)
    assert body.count("event: map_layer\n") == 1 and '"id": "agent-schools"' in body
    assert body.count("event: map_action\n") == 1


# --- no map plugin is no map ----------------------------------------------------------------------

@pytest.fixture()
def without_the_map(monkeypatch):
    from agent_runtime.plugins.builtin import builtin_plugins
    from agent_runtime.plugins.packages import discover

    reg = PluginRegistry([*builtin_plugins(), *discover()], disabled=["map"])
    monkeypatch.setattr(plugins, "registry", lambda: reg)
    return reg


def _named(name):
    from langchain_core.tools import StructuredTool

    return StructuredTool.from_function(func=lambda: "ok", name=name, description=name)


def test_a_turn_has_a_map_by_default_and_not_when_it_is_chat_only():
    assert client_profile.has_map() is True
    token = client_profile.set_chat_only(True)
    try:
        assert client_profile.has_map() is False
    finally:
        client_profile.reset_chat_only(token)


def test_without_the_plugin_the_turn_has_no_map_but_is_not_the_platforms_profile(without_the_map):
    assert client_profile.has_map() is False and client_profile.chat_only() is False
    # What belongs to the platform as a client is untouched: its searches, its evidence filter.
    assert client_profile.graph_search_allowed() and client_profile.agent_kb_allowed()
    assert client_profile.chat_only_search_methods(["neo4j_search"]) == ["neo4j_search"]


def test_without_the_plugin_the_map_only_tools_are_not_offered_and_the_rest_are(without_the_map):
    tools = [_named(n) for n in ("add_map_layer", "add_raster_layer", "map_action", "admin_boundary",
                                 "neo4j_search")]
    kept = [t.name for t in ef.prepare_peer_tools(tools)]
    assert "admin_boundary" in kept and "neo4j_search" in kept
    assert not {"add_map_layer", "add_raster_layer", "map_action"} & set(kept)


def test_with_the_plugin_the_map_only_tools_are_offered():
    kept = [t.name for t in ef.prepare_peer_tools([_named("add_map_layer"), _named("admin_boundary")])]
    assert {"add_map_layer", "admin_boundary"} <= set(kept)


def _loop_prompt():
    """The single loop's system prompt for a turn, as make_loop_fn builds it."""
    from agent_runtime import single_loop

    turn = plugins.TurnContext(peer="analyze", thread_id="t")
    turn.handles["single_loop"] = True
    return single_loop.system_prompt(turn)


def test_without_the_plugin_the_loop_is_told_there_is_no_map_and_not_the_opposite(without_the_map):
    """The live-map paragraph is replaced, as in the peers' prompts, not followed by a note that
    contradicts it (stage 149)."""
    from agent_runtime.supervisor.prompts import CHAT_ONLY_DISPLAY_RULE, VISUALIZATION_ROUTES_RULE

    prompt = _loop_prompt()
    assert CHAT_ONLY_DISPLAY_RULE in prompt and client_profile.CHAT_ONLY_NOTE in prompt
    assert VISUALIZATION_ROUTES_RULE not in prompt and "interactive map, which they" not in prompt


def test_without_the_plugin_the_peers_are_told_there_is_no_map(without_the_map):
    from agent_runtime.supervisor.prompts import CHAT_ONLY_DISPLAY_RULE, VISUALIZATION_ROUTES_RULE

    prompt = ef.peer_system_prompt("before " + VISUALIZATION_ROUTES_RULE + " after")
    assert CHAT_ONLY_DISPLAY_RULE in prompt and VISUALIZATION_ROUTES_RULE not in prompt


def test_with_the_plugin_the_loops_prompt_is_what_it_was():
    """Unchanged on a turn with a map: moving the map paragraph to a plugin section at the end
    cost 27% more model calls on the map turns stage 149 measured, and was withdrawn."""
    from agent_runtime import single_loop
    from agent_runtime.supervisor.prompts import (
        ANALYSIS_WORKFLOW_PROMPT, CHAT_ONLY_DISPLAY_RULE, VISUALIZATION_ROUTES_RULE)

    prompt = _loop_prompt()
    assert prompt.count(VISUALIZATION_ROUTES_RULE) == 1 and CHAT_ONLY_DISPLAY_RULE not in prompt
    assert client_profile.CHAT_ONLY_NOTE not in prompt
    # The paragraph stays where the analyze prompt has it, not moved to the end.
    head = ANALYSIS_WORKFLOW_PROMPT.split(VISUALIZATION_ROUTES_RULE)[1][:60]
    assert prompt.index(VISUALIZATION_ROUTES_RULE) < prompt.index(head)
    assert single_loop.persona() in prompt


def test_a_chat_only_turn_of_the_loop_is_told_there_is_no_map(monkeypatch):
    from agent_runtime.supervisor.prompts import CHAT_ONLY_DISPLAY_RULE, VISUALIZATION_ROUTES_RULE

    monkeypatch.setattr(client_profile, "chat_only", lambda: True)
    monkeypatch.setattr(client_profile, "has_map", lambda: False)
    prompt = _loop_prompt()
    assert CHAT_ONLY_DISPLAY_RULE in prompt and client_profile.CHAT_ONLY_NOTE in prompt
    assert VISUALIZATION_ROUTES_RULE not in prompt


def _claim_turn(**over):
    turn = {"answer": "The tracts are now shown on the map.", "tool_calls": [], "tool_results": [],
            "task": "show the tracts", "tools_bound": ["add_map_layer", "admin_boundary"],
            "map_on_screen": False, "blocked": False}
    turn.update(over)
    return turn


def _single_ctx():
    ctx = plugins.TurnContext(peer="analyze")
    ctx.handles["single_loop"] = True
    return ctx


def test_the_maps_check_returns_the_observation_for_an_undelivered_claim():
    from agent_runtime.plugins.packages.map import map_claim_check
    from agent_runtime.supervisor import graph as g

    assert map_claim_check(_claim_turn(), _single_ctx()) == g._MAP_NOT_DELIVERED_OBSERVATION


@pytest.mark.parametrize("over,single", [
    ({}, False),                                                  # a peer's session: its own check
    ({"answer": "Here are the tract counts: 48."}, True),         # no claim
    ({"map_on_screen": True}, True),                              # a layer from an earlier turn
    ({"blocked": True}, True),                                    # stopped for another capability
    ({"tools_bound": ["admin_boundary"]}, True),                  # could not deliver one anyway
], ids=["peer", "no-claim", "on-screen", "blocked", "cannot-deliver"])
def test_the_maps_check_stays_quiet(over, single):
    from agent_runtime.plugins.packages.map import map_claim_check

    ctx = _single_ctx() if single else plugins.TurnContext(peer="analyze")
    assert map_claim_check(_claim_turn(**over), ctx) is None


def test_the_maps_check_stays_quiet_when_a_layer_was_delivered():
    from agent_runtime.plugins.packages.map import map_claim_check

    # The descriptor shape test_map_delivery.py holds the delivery boundary to.
    layer = json.dumps({"ok": True, "map_layer": {"url": "/agent/files/file_a1/download",
                                                  "label": "Tracts", "render": "shapes", "count": 48}})
    turn = _claim_turn(tool_calls=[{"name": "add_map_layer", "args": {}, "id": "c1"}],
                       tool_results=[{"name": "add_map_layer", "tool_call_id": "c1", "content": layer}])
    assert map_claim_check(turn, _single_ctx()) is None


def test_without_the_plugin_an_answer_that_claims_a_map_is_corrected(without_the_map):
    from agent_runtime.supervisor import graph as g

    said = "The county boundary is now on your interactive map; pan and zoom to explore it."
    out = g._correct_artifact_claims(said, {"tool_calls": [], "tool_results": []}, "show the county")
    assert client_profile.CHAT_ONLY_CORRECTION in out


def _loop_session(turn, script):
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
    from langchain_core.tools import StructuredTool

    from agent_runtime.code_loop import OwnPeerSession

    seen: list = []

    class Fake(GenericFakeChatModel):
        def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ANN003
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001
            seen.append(list(messages))
            return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

    tool = StructuredTool.from_function(func=lambda: "ok", name="add_map_layer", description="x")
    return OwnPeerSession(Fake(messages=iter(script)), [tool], "SYSTEM", "conv::single",
                          step_context=turn), seen


@pytest.mark.parametrize("single", [True, False], ids=["single-loop", "peer-session"])
def test_in_a_session_the_claim_is_handed_back_once_by_the_right_check(monkeypatch, tmp_path, single):
    from langchain_core.messages import AIMessage, HumanMessage

    from agent_runtime import code_loop
    from agent_runtime.supervisor import graph as g

    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path))
    code_loop.THREADS.clear()
    turn = _single_ctx() if single else None
    session, seen = _loop_session(turn, [AIMessage(content="The tracts are on the map."),
                                         AIMessage(content="Here are the tract counts.")])
    with turn_log.bind(turn_log.new_log(), "analyze", None):
        run = session.run("show the tracts on the map")
    assert run.answer == "Here are the tract counts."
    handed = [m.content for m in seen[1] if isinstance(m, HumanMessage)]
    assert handed[-1] == g._MAP_NOT_DELIVERED_OBSERVATION
    # The single loop's came from the map plugin; a peer's from the loop's own check.
    assert session.checks_handled == ({"plugin:map"} if single else {code_loop.CHECK_MAP_CLAIM})
    code_loop.THREADS.clear()
