"""A layer list and a legend as panel elements (architecture stage 226; plugin-system-plan.md,
frontend level 1: "What a panel is made of ... a layer list and a legend").

Under test: the declaration. A `layers` element lists the layers on the map that its selector
matches, each with a switch to show or hide it; a `legend` element shows those layers' legends.
Both name their layers as a map button does (the tool that drew them, a source, part of a label,
a group), never by id, and both are live views of the map, so they take no placeholders. Neither
reaches the server: the page draws them from its own layer state (`npm run check:mapbuttons` holds
the page's half). A user's panel takes them through the same validator.
"""
from __future__ import annotations

import json

import pytest

from agent_runtime import sandboxed_plugins as sp
from agent_runtime.plugins import catalog
from agent_runtime.plugins.builtin import builtin_plugins
from agent_runtime.plugins.manifest import PluginError, validate_panel


def panel(*elements):
    return {"title": "Layers", "slot": "sidebar", "elements": list(elements)}


@pytest.mark.parametrize("el", [
    {"type": "layers", "layers": {"tool": ["dem_for_region", "terrain_derivative"]}},
    {"type": "layers", "layers": {"source": "overpass"}, "label": "From OpenStreetMap"},
    {"type": "legend", "layers": {"label": "flood"}},
    {"type": "legend", "layers": {"group": "Schools", "tool": "overpass_search"}, "label": "Key"},
])
def test_a_layer_list_or_legend_is_a_declared_element(el):
    validate_panel("p", panel(el))


@pytest.mark.parametrize("el,needle", [
    ({"type": "layers"}, "layers must name at least one of"),
    ({"type": "legend", "layers": {}}, "layers must name at least one of"),
    ({"type": "layers", "layers": {"id": "lyr_1"}}, "layers: unknown condition id"),
    ({"type": "layers", "layers": {"tool": "not a name"}}, "layers.tool"),
    ({"type": "legend", "layers": {"label": ""}}, "layers.label"),
    ({"type": "layers", "layers": {"label": "{place}"}}, "takes no placeholders"),
    ({"type": "layers", "layers": {"source": "osm"}, "label": "x" * 61}, "label needs 1 to 60"),
    ({"type": "legend", "layers": {"source": "osm"}, "html": "<b>"}, "unknown key html"),
])
def test_a_bad_layer_view_stops_the_boot_with_the_reason(el, needle):
    with pytest.raises(PluginError) as err:
        validate_panel("p", panel(el))
    assert needle in str(err.value)


def test_terrain_lists_the_terrain_layers_on_the_map():
    terrain = next(p for p in builtin_plugins() if p.id == "terrain")
    views = [el for el in terrain.panel["elements"] if el["type"] == "layers"]
    assert len(views) == 1
    assert set(views[0]["layers"]["tool"]) == {"dem_for_region", "terrain_derivative", "inundation_at_level"}


def test_the_plugin_list_serves_the_layer_view():
    rows = {r["id"]: r for r in catalog.describe(fresh=True)["plugins"]}
    assert any(el["type"] == "layers" for el in rows["terrain"]["panel"]["elements"])


def test_a_layer_view_is_never_run_by_the_server():
    from agent_runtime import panel_run

    terrain = next(p for p in builtin_plugins() if p.id == "terrain")
    for el in terrain.panel["elements"]:
        if el["type"] in ("layers", "legend"):
            assert not [b for b in panel_run._tool_buttons(terrain, el.get("label") or "") if b.get("type") != "button"]


def test_a_user_s_panel_may_list_layers_and_show_a_legend():
    manifest = {"name": "flood-key", "description": "A legend for flood layers.", "license": "MIT",
                "panel": panel({"type": "legend", "layers": {"label": "flood"}, "label": "Flood depth"},
                               {"type": "layers", "layers": {"label": "flood"}})}
    checked = sp.check({"plugin.json": json.dumps(manifest).encode()})
    assert checked["ok"], checked["issues"]
    bad = {**manifest, "panel": panel({"type": "layers", "layers": {"label": "{x}"}})}
    issues = [i["message"] for i in sp.check({"plugin.json": json.dumps(bad).encode()})["issues"]]
    assert any("takes no placeholders" in m for m in issues), issues
