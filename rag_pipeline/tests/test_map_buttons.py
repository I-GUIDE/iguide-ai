"""A panel button that changes layers already on the map (architecture stage 221; plugin-system
-plan.md, frontend level 1, "a button ... calls a level 2 action").

The press never reaches the server: the page applies the change as it applies a press in the layer
panel. What the server holds is the declaration, checked at boot like every panel, so the page is
handed only actions it can apply and selectors it can match. The page's half (which layers a
button names, the change it makes) is `npm run check:mapbuttons`.
"""
from __future__ import annotations

import pytest

from agent_runtime import map_control
from agent_runtime.plugins import catalog
from agent_runtime.plugins.builtin import builtin_plugins
from agent_runtime.plugins.manifest import MAP_BUTTON_ACTIONS, PluginError, validate_panel

def terrain():
    return next(p for p in builtin_plugins() if p.id == "terrain")


FIELDS = [{"type": "input", "id": "name", "label": "Group name"}]


def panel(*buttons, fields=FIELDS):
    return {"title": "Layers", "slot": "composer", "elements": [*fields, *buttons]}


def button(**map_):
    return {"type": "button", "label": "Do it", "action": "map", "map": map_}


@pytest.mark.parametrize("b", [
    button(action="show_only", layers={"tool": ["dem_for_region", "terrain_derivative"]}),
    button(action="hide", layers={"source": "overpass"}),
    button(action="group", layers={"tool": "overpass_search"}, label="{name}"),
    button(action="opacity", layers={"label": "buffer"}, value=0.4),
    button(action="color", layers={"group": "{name}"}, color="#ea580c"),
    button(action="zoom_to", layers={"label": "flood"}),
])
def test_a_map_button_is_a_declared_panel_action(b):
    validate_panel("p", panel(b))


@pytest.mark.parametrize("b,needle", [
    ({"type": "button", "label": "X", "action": "map"}, "map must be an object"),
    (button(action="list", layers={"tool": "x"}), "map.action must be one of"),
    (button(action="hide"), "map.layers must name at least one of"),
    (button(action="hide", layers={}), "map.layers must name at least one of"),
    (button(action="hide", layers={"name": "x"}), "map.layers: unknown condition name"),
    (button(action="hide", layers={"tool": []}), "map.layers.tool"),
    (button(action="hide", layers={"tool": "not a name"}), "map.layers.tool"),
    (button(action="hide", layers={"label": "{place}"}), "names ['place']"),
    (button(action="group", layers={"tool": "x"}), "map.label"),
    (button(action="opacity", layers={"tool": "x"}, value=1.5), "map.value"),
    (button(action="color", layers={"tool": "x"}, color="red"), "map.color"),
    (button(action="hide", layers={"tool": "x"}, colour="#000000"), "map: unknown key colour"),
])
def test_a_bad_map_button_stops_the_boot_with_the_reason(b, needle):
    with pytest.raises(PluginError) as err:
        validate_panel("p", panel(b))
    assert needle in str(err.value)


def test_every_button_action_is_one_the_agent_s_map_action_also_has():
    """One vocabulary for the page's layer changes: a button offers nothing `map_action` lacks."""
    assert MAP_BUTTON_ACTIONS <= set(map_control.ACTIONS) - {"list"}


def test_terrain_s_panel_acts_on_the_layers_its_own_tools_drew():
    maps = [el for el in terrain().panel["elements"] if el.get("action") == "map"]
    assert {m["map"]["action"] for m in maps} == {"show_only", "hide"}
    names = {t for m in maps for t in m["map"]["layers"]["tool"]}
    assert names == {"dem_for_region", "terrain_derivative", "inundation_at_level"}


def test_terrain_s_map_buttons_name_tools_terrain_binds():
    from agent_runtime.terrain_tools import make_terrain_tools

    bound = {t.name for t in make_terrain_tools()}
    named = {t for el in terrain().panel["elements"] if el.get("action") == "map"
             for t in el["map"]["layers"]["tool"]}
    assert named and named <= bound


def test_the_plugin_list_serves_the_map_buttons():
    rows = {r["id"]: r for r in catalog.describe()["plugins"]}
    acts = [el for el in rows["terrain"]["panel"]["elements"] if el.get("action") == "map"]
    assert acts and all(el["map"]["layers"] for el in acts)


def test_a_map_button_is_never_run_by_the_server():
    """panel_run reads tool buttons only, so a map button gives the server nothing to call."""
    from agent_runtime import panel_run

    for el in terrain().panel["elements"]:
        if el.get("action") == "map":
            assert all(b.get("action") == "tool" for b in panel_run._tool_buttons(terrain(), el["label"]))
    assert not [b for b in panel_run._tool_buttons(terrain(), "dem_for_region") if b.get("action") == "map"]
