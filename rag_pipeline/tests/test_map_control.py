"""The agent's control of the layers on the user's map (architecture stage 117).

Under test: the request's ``mapState`` is read and bounded; ``map_action`` resolves layers by id
or label and refuses an unknown or ambiguous name with the layers present; each action changes
the turn's view of the map, so a later call sees it; a layer the turn delivered joins the map;
the stream sends a ``map_action`` event for a successful action and none for a chat-only turn; the
plugin binds only when a map is on the other end, never on a chat-only turn, and an identical call
is never answered from the turn's log.
"""
from __future__ import annotations

import json

import pytest

from agent_runtime import map_control

LAYERS = [{"id": "lyr_tracts", "label": "Champaign County tracts", "kind": "geojson", "visible": True},
          {"id": "lyr_dem", "label": "Elevation (DEM)", "kind": "raster", "visible": True},
          {"id": "lyr_depth", "label": "Flood depth at 3 m", "kind": "raster", "visible": True}]


@pytest.fixture
def on_map():
    token = map_control.set_state(LAYERS)
    yield
    map_control.reset_state(token)


def test_the_request_state_is_read_bounded_and_cleaned():
    body = {"mapState": [{"id": "a", "label": "  A\nlayer  ", "kind": "geojson", "visible": False},
                         {"id": "a", "label": "dup"}, {"label": "no id"}, "junk",
                         {"id": "b", "label": "x" * 500}] + [{"id": f"n{i}"} for i in range(100)]}
    state = map_control.requested(body)
    assert state[0] == {"id": "a", "label": "A layer", "kind": "geojson", "visible": False}
    assert [l["id"] for l in state[:2]] == ["a", "b"] and len(state[1]["label"]) == map_control.MAX_LABEL
    assert len(state) <= map_control.MAX_LAYERS
    assert map_control.requested({}) is None, "no state sent: the tool is not offered"
    assert map_control.requested({"mapState": []}) == [], "an empty map is still a map"
    assert map_control.requested({"mapState": {"layers": [{"id": "z"}]}})[0]["id"] == "z"


def test_list_reads_the_map_top_first(on_map):
    out = map_control.apply("list")
    assert [l["id"] for l in out["layers"]] == ["lyr_depth", "lyr_dem", "lyr_tracts"]


def test_show_only_hides_every_other_layer_and_a_later_list_sees_it(on_map):
    out = map_control.apply("show_only", ["flood depth"])
    assert out["ok"] and out["map_action"] == {"action": "show_only", "ids": ["lyr_depth"]}
    assert {l["id"]: l["visible"] for l in map_control.apply("list")["layers"]} == {
        "lyr_depth": True, "lyr_dem": False, "lyr_tracts": False}


@pytest.mark.parametrize("ref,needle", [("rivers", "no layer on the map is named"),
                                        ("a", "matches 3 layers"), ("", "needs `layers`")])
def test_an_unknown_or_ambiguous_name_is_refused_with_the_layers_present(on_map, ref, needle):
    out = map_control.apply("hide", [ref] if ref else [])
    assert out["ok"] is False and needle in out["error"]
    assert [l["id"] for l in out["layers_on_map"]] == ["lyr_depth", "lyr_dem", "lyr_tracts"]


def test_a_label_matches_exactly_before_by_part(on_map):
    token = map_control.set_state(LAYERS + [{"id": "x", "label": "Elevation", "kind": "raster"}])
    try:
        assert map_control.apply("hide", ["elevation"])["map_action"]["ids"] == ["x"]
    finally:
        map_control.reset_state(token)


def test_rename_opacity_remove_and_reorder(on_map):
    assert map_control.apply("rename", ["lyr_dem"], label="Ground height")["map_action"] == {
        "action": "rename", "ids": ["lyr_dem"], "label": "Ground height"}
    assert map_control.apply("rename", ["lyr_dem", "lyr_depth"], label="x")["ok"] is False
    assert map_control.apply("opacity", ["Ground height"], value=0.4)["map_action"]["value"] == 0.4
    assert map_control.apply("opacity", ["lyr_dem"], value=2)["ok"] is False
    assert map_control.apply("send_to_back", ["lyr_depth"])["ok"]
    assert [l["id"] for l in map_control.apply("list")["layers"]][-1] == "lyr_depth"
    assert map_control.apply("bring_to_front", ["lyr_depth"])["ok"]
    assert map_control.apply("list")["layers"][0]["id"] == "lyr_depth"
    assert map_control.apply("remove", ["tracts"])["ok"]
    assert "lyr_tracts" not in [l["id"] for l in map_control.apply("list")["layers"]]


def test_without_a_map_the_action_says_so():
    token = map_control.set_state(None)
    try:
        assert map_control.apply("list")["ok"] is False
        assert not map_control.offered()
    finally:
        map_control.reset_state(token)


def test_a_layer_the_turn_delivered_can_be_acted_on(on_map):
    map_control.note_delivered({"id": "lyr_schools", "label": "Schools", "kind": "geojson"})
    assert map_control.apply("hide", ["schools"])["map_action"]["ids"] == ["lyr_schools"]


def test_the_event_is_read_from_a_successful_result_only(on_map):
    ok = json.dumps(map_control.apply("hide", ["lyr_dem"]))
    assert map_control.event_from_output(ok) == {"action": "hide", "ids": ["lyr_dem"]}
    bad = json.dumps(map_control.apply("hide", ["nothing-like-this"]))
    assert map_control.event_from_output(bad) is None
    assert map_control.event_from_output(json.dumps({"ok": True, "map_action": {"action": "explode"}})) is None


def test_the_stream_sends_a_map_action_event_and_none_on_a_chat_only_turn(on_map):
    from agent_runtime import client_profile, executor_factory as ef, streaming_trace as st

    seen = []
    output = json.dumps(map_control.apply("hide", ["lyr_dem"]))
    # The call ran, through the path every loop's calls take; the map plugin sends the event
    # from its result (stage 138; it was a block in the trace callback).
    with st.trace_context(lambda e: seen.append((e.get("event"), e.get("data"))), agent_dev=False):
        ef.run_tool_with_memo("map_action", {"action": "hide"}, "call_1", lambda: output)
    assert [(n, {k: d.get(k) for k in ("action", "ids")}) for n, d in seen if n == "map_action"] == [
        ("map_action", {"action": "hide", "ids": ["lyr_dem"]})]

    seen.clear()
    token = client_profile.set_chat_only(True)
    try:
        with st.trace_context(lambda e: seen.append((e.get("event"), e.get("data"))), agent_dev=False):
            ef.run_tool_with_memo("map_action", {"action": "hide"}, "call_2", lambda: output)
    finally:
        client_profile.reset_chat_only(token)
    assert not [s for s in seen if s[0] == "map_action"]


def test_the_plugin_binds_only_with_a_map_and_is_never_answered_from_the_log():
    from agent_runtime import plugins, turn_log

    reg = plugins.registry()
    ctx = lambda: plugins.TurnContext(peer="analyze", thread_id="t")  # noqa: E731
    assert "map_action" not in [t.name for t in reg.resolve_tools(ctx())]
    token = map_control.set_state([])
    try:
        assert "map_action" in [t.name for t in reg.resolve_tools(ctx())]
    finally:
        map_control.reset_state(token)
    assert "map_action" in reg.tool_names_flagged("map_only")
    assert not turn_log.is_idempotent("map_action")


def test_list_says_what_this_turn_already_changed(on_map):
    """Live, a final 'list' read the agent's own hide and zoom as the state it found."""
    assert "changed_by_you_this_turn" not in map_control.apply("list")
    map_control.apply("hide", ["lyr_tracts"])
    map_control.apply("zoom_to", ["lyr_dem"])
    out = map_control.apply("list")
    assert out["changed_by_you_this_turn"] == ["hide Champaign County tracts", "zoom_to Elevation (DEM)"]
    assert "not in this state when the turn began" in out["note"]
