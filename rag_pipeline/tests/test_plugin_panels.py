"""Panels a plugin declares for the map UI (architecture stage 118).

A panel is data: a widget the page ships, named, or elements the page draws. A bad declaration
stops the boot with the plugin's id, as any bad manifest does, and the plugin list carries a good
one to the UI.
"""
from __future__ import annotations

import pytest

from agent_runtime.plugins import catalog
from agent_runtime.plugins.manifest import Plugin, PluginError, validate_panel

GOOD = {"title": "Terrain", "slot": "composer", "elements": [
    {"type": "text", "text": "Elevation."},
    {"type": "input", "id": "place", "label": "Place"},
    {"type": "choice", "id": "product", "label": "Show",
     "options": [{"value": "slope", "label": "Slope"}, {"value": "aspect", "label": "Aspect"}],
     "default": "slope"},
    {"type": "button", "label": "Go", "action": "prompt", "template": "Show the {product} of {place}."},
]}


def test_a_good_panel_and_a_widget_pass():
    validate_panel("p", GOOD)
    validate_panel("p", {"title": "Sat", "slot": "sidebar", "widget": "rs-embed-operations"})


@pytest.mark.parametrize("panel,needle", [
    ("x", "must be a mapping"),
    ({**GOOD, "title": ""}, "title"),
    ({**GOOD, "slot": "header"}, "slot must be one of"),
    ({**GOOD, "widget": "w"}, "exactly one of widget or elements"),
    ({"title": "T", "slot": "composer"}, "exactly one of widget or elements"),
    ({"title": "T", "slot": "composer", "widget": "Bad Name"}, "lowercase name"),
    ({**GOOD, "elements": []}, "1 to 30"),
    ({**GOOD, "elements": [{"type": "script", "src": "x.js"}]}, "type must be one of"),
    ({**GOOD, "elements": [{"type": "input", "id": "Place", "label": "P"}]}, "unique lowercase identifier"),
    ({**GOOD, "elements": [{"type": "input", "id": "a", "label": "A"}, {"type": "input", "id": "a", "label": "B"}]},
     "unique lowercase identifier"),
    ({**GOOD, "elements": [{"type": "choice", "id": "c", "label": "C", "options": []}]}, "options must be"),
    ({**GOOD, "elements": [{"type": "choice", "id": "c", "label": "C", "default": "z",
                            "options": [{"value": "a", "label": "A"}]}]}, "default is not one"),
    ({**GOOD, "elements": [{"type": "button", "label": "Go", "action": "run_tool", "template": "x"}]},
     "action must be one of"),
    ({**GOOD, "elements": [{"type": "button", "label": "Go", "action": "prompt", "template": "Show {where}."}]},
     "no earlier input or choice declares"),
])
def test_a_bad_panel_is_refused_with_the_reason(panel, needle):
    with pytest.raises(PluginError, match=needle):
        validate_panel("p", panel)


def test_a_manifest_with_a_bad_panel_stops_at_construction():
    with pytest.raises(PluginError, match="plugin demo: panel"):
        Plugin(id="demo", peers={"analyze"}, order=1, panel={"title": "T", "slot": "x", "widget": "w"})


def test_the_plugin_list_carries_the_declared_panels():
    rows = {r["id"]: r for r in catalog.describe(fresh=True)["plugins"]}
    assert rows["rs_embed"]["panel"] == {"title": "Satellite embeddings", "slot": "composer",
                                         "widget": "rs-embed-operations"}
    terrain = rows["terrain"]["panel"]
    validate_panel("terrain", terrain)
    assert [e["type"] for e in terrain["elements"]] == ["text", "input", "choice", "button", "button",
                                                        "text", "input", "input", "button",
                                                        "text", "button", "button"]
    assert [e.get("action") for e in terrain["elements"] if e["type"] == "button"] == [
        "prompt", "prompt", "tool", "map", "map"]       # map buttons since stage 221
    assert "panel" not in rows["kb"]
