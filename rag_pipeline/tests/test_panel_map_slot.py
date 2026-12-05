"""A panel as a control on the map (architecture stage 227; plugin-system-plan.md, frontend level 1,
"Where a panel goes: ... a control on the map").

Under test: the declaration. `slot: "map"` is a third place a declared panel may go, beside
`composer` and `sidebar`, for built-ins and users' plugins alike. The page draws it as a card over
the map that stays open while the user moves between tabs (the map plugin's `map.controls` slot,
filled by the map-buttons plugin); a page without a map draws it above the composer. The page's
half is `npm run check:panels`.
"""
from __future__ import annotations

import json

import pytest

from agent_runtime import sandboxed_plugins as sp
from agent_runtime.plugins.manifest import PANEL_SLOTS, PluginError, validate_panel

KEY = {"title": "Flood key", "slot": "map", "elements": [
    {"type": "legend", "layers": {"label": "flood"}},
    {"type": "layers", "layers": {"label": "flood"}}]}


def test_a_panel_may_sit_on_the_map():
    assert PANEL_SLOTS >= {"composer", "sidebar", "map"}
    validate_panel("p", KEY)


def test_a_slot_outside_the_three_is_refused():
    with pytest.raises(PluginError) as err:
        validate_panel("p", {**KEY, "slot": "header"})
    assert "slot must be one of" in str(err.value) and "'map'" in str(err.value)


def test_a_user_s_panel_may_sit_on_the_map():
    manifest = {"name": "flood-key", "description": "A key for flood layers.", "license": "MIT", "panel": KEY}
    checked = sp.check({"plugin.json": json.dumps(manifest).encode()})
    assert checked["ok"], checked["issues"]
    assert checked["panel"]["slot"] == "map"
