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
                                                        "text", "input", "input", "button", "table",
                                                        "layers", "button", "button"]  # 226
    assert [e.get("action") for e in terrain["elements"] if e["type"] == "button"] == [
        "prompt", "prompt", "tool", "map", "map"]       # map buttons since stage 221
    assert "panel" not in rows["kb"]


# --- a table bound to a tool result (stage 223) -------------------------------------------------

_RUN = {"type": "button", "label": "Run", "action": "tool", "tool": "zones", "args": {"k": 3}}
_TABLE = {"type": "table", "tool": "zones", "rows": "result.zones",
          "columns": [{"key": "id", "label": "Zone"}, {"key": "stats.mean", "label": "Mean"}]}


def test_a_table_shows_the_result_of_one_of_the_panel_s_tool_buttons():
    validate_panel("p", {"title": "Z", "slot": "composer", "elements": [_RUN, _TABLE]})
    validate_panel("p", {"title": "Z", "slot": "composer", "elements": [
        {**_TABLE, "rows": None}, _RUN]})                  # anywhere in the panel; no rows: one row


@pytest.mark.parametrize("table,needle", [
    ({**_TABLE, "tool": "other"}, "names other, which no tool button of this panel runs"),
    ({**_TABLE, "columns": []}, "columns must be 1 to 8"),
    ({**_TABLE, "columns": [{"key": "id"}] * 9}, "columns must be 1 to 8"),
    ({**_TABLE, "columns": [{"key": "a b", "label": "A"}]}, "key must be a field name"),
    ({**_TABLE, "columns": [{"key": "id", "label": ""}]}, "label needs 1 to 40"),
    ({**_TABLE, "rows": "zones[0]"}, "rows must be a field name"),
    ({**_TABLE, "html": "<b>"}, "unknown key html"),
])
def test_a_bad_table_stops_the_boot(table, needle):
    with pytest.raises(PluginError, match=needle):
        validate_panel("p", {"title": "Z", "slot": "composer", "elements": [_RUN, table]})


def test_terrain_shows_the_elevation_it_fetched_as_a_table():
    rows = {r["id"]: r for r in catalog.describe(fresh=True)["plugins"]}
    tables = [e for e in rows["terrain"]["panel"]["elements"] if e["type"] == "table"]
    assert len(tables) == 1 and tables[0]["tool"] == "dem_for_region"
    keys = [c["key"] for c in tables[0]["columns"]]
    # Every column is a key dem_for_region's result carries (terrain_tools._stats and its own).
    assert set(keys) <= {"min_m", "max_m", "mean_m", "relief_m", "ground_resolution_m"}
