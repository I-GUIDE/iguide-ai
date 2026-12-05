"""Typed fields in a declared panel (architecture stage 230; plugin-system-plan.md, frontend level 1,
"What a panel is made of: ... a field (text, number, choice, date, an area drawn on the map)").

Under test:
- an ``input`` may declare ``kind``: ``text`` (the default, as before), ``number``, ``date`` or
  ``area``; a number or date field may declare ``min`` and ``max`` of its kind, and its ``default``
  must be one of its values; an area field has no default, because its value is the region drawn on
  the map, written ``west,south,east,north`` in degrees;
- a tool button whose argument is exactly one typed field gets a value of that kind, checked by the
  server when it is pressed (``panel_run``): a number arrives as a number, and a value outside the
  field's kind or range is refused with the reason, before anything runs;
- a placeholder inside longer text is text, as before;
- a user's plugin declares typed fields the same way.
The page's half is ``npm run check:panels`` (``fieldProblem``, ``toolArgs``, ``areaText``).
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from agent_runtime import panel_run
from agent_runtime import sandboxed_plugins as sp
from agent_runtime.plugins.manifest import INPUT_KINDS, PluginError, field_value, validate_panel

RADIUS = {"type": "input", "id": "radius", "label": "Radius (km)", "kind": "number", "min": 0.1, "max": 50,
          "default": 5}
DAY = {"type": "input", "id": "day", "label": "Date", "kind": "date", "min": "2015-01-01"}
AREA = {"type": "input", "id": "area", "label": "Area"}
AREA = {**AREA, "kind": "area"}
BUTTON = {"type": "button", "label": "Summarise", "action": "tool", "tool": "zone_summary",
          "args": {"radius_km": "{radius}", "date": "{day}", "bbox": "{area}", "note": "around {day}"}}
PANEL = {"title": "Summary", "slot": "composer", "elements": [RADIUS, DAY, AREA, BUTTON]}


def test_the_four_kinds():
    assert INPUT_KINDS == {"text", "number", "date", "area"}
    validate_panel("p", PANEL)


def test_an_input_without_a_kind_is_text_as_before():
    validate_panel("p", {"title": "t", "slot": "composer", "elements": [
        {"type": "input", "id": "q", "label": "Question", "default": "anything at all"}]})


@pytest.mark.parametrize("el, says", [
    ({**RADIUS, "kind": "colour"}, "kind must be one of"),
    ({**RADIUS, "min": 10, "max": 1}, "min is more than max"),
    ({**RADIUS, "default": 80}, "default 80 is above max 50"),
    ({**RADIUS, "default": "five"}, "default 'five' is not a number"),
    ({**RADIUS, "max": True}, "max must be a number"),
    ({**DAY, "default": "2014-12-31"}, "default '2014-12-31' is before min 2015-01-01"),
    ({**DAY, "min": "2015-02-30"}, "min must be a date written YYYY-MM-DD"),
    ({**AREA, "default": "0,0,1,1"}, "an area has no default"),
    ({**AREA, "min": 1}, "an area has no min or max"),
    ({"type": "input", "id": "q", "label": "Q", "min": 1}, "only a number or a date has a min or max"),
])
def test_a_bad_typed_field_is_refused_with_the_reason(el, says):
    with pytest.raises(PluginError) as err:
        validate_panel("p", {"title": "t", "slot": "composer", "elements": [el]})
    assert says in str(err.value)


@pytest.mark.parametrize("el, value, out", [
    (RADIUS, 2.5, 2.5), (RADIUS, "12", 12), (RADIUS, "0.5", 0.5), (DAY, "2020-06-01", "2020-06-01"),
    (AREA, "-88.3,40.05,-88.15,40.16", "-88.3,40.05,-88.15,40.16"),
    (AREA, " -88.3, 40.05 ,-88.15,40.16 ", "-88.3,40.05,-88.15,40.16"),
])
def test_a_value_of_the_field_s_kind_passes(el, value, out):
    assert field_value(el, value) == out


@pytest.mark.parametrize("el, value, says", [
    (RADIUS, "far", "is not a number"), (RADIUS, True, "is not a number"), (RADIUS, 0, "below min 0.1"),
    (RADIUS, 51, "above max 50"), (DAY, "yesterday", "date written YYYY-MM-DD"),
    (DAY, "2014-01-01", "before min 2015-01-01"), (AREA, "1,2,3", "west,south,east,north"),
    (AREA, "-88,40,-89,41", "west is not less than east"), (AREA, "0,95,1,96", "latitude"),
])
def test_a_value_outside_the_kind_is_refused(el, value, says):
    with pytest.raises(ValueError) as err:
        field_value(el, value)
    assert says in str(err.value)


def plugin():
    return SimpleNamespace(panel=PANEL)


def test_a_button_s_typed_argument_is_checked_and_converted_when_pressed():
    args = {"radius_km": "7.5", "date": "2020-06-01", "bbox": "-88.3,40.05,-88.15,40.16", "note": "around then"}
    button = panel_run.declared_button(plugin(), "zone_summary", args)
    assert button is not None
    clean = panel_run._check_args(button, args, panel_run._fields(plugin()))
    assert clean["radius_km"] == 7.5 and clean["date"] == "2020-06-01"
    assert clean["note"] == "around then"   # inside longer text, a placeholder is text


def test_a_value_out_of_range_is_refused_before_anything_runs():
    with pytest.raises(panel_run.PanelRunError) as err:
        panel_run._check_args(BUTTON, {"radius_km": 500}, panel_run._fields(plugin()))
    assert "Radius (km)" in str(err.value) and "above max 50" in str(err.value)


def test_run_refuses_a_bad_area_before_the_tool_is_resolved(monkeypatch):
    from agent_runtime import plugins

    class Registry:
        def get(self, _id):
            return SimpleNamespace(panel=PANEL, when=lambda ctx: pytest.fail("the gate was asked"))

    monkeypatch.setattr(plugins, "registry", lambda: Registry())
    with pytest.raises(panel_run.PanelRunError) as err:
        panel_run.run("p", "zone_summary", {"bbox": "the whole world"}, thread_id="t1")
    assert "Area" in str(err.value) and "west,south,east,north" in str(err.value)


def test_a_user_s_plugin_declares_typed_fields():
    tool = {"name": "zone_summary", "description": "Summarise the zones in a box.",
            "parameters": {"radius_km": {"type": "number", "description": "radius"},
                           "date": {"type": "string", "description": "date"},
                           "bbox": {"type": "string", "description": "box"},
                           "note": {"type": "string", "description": "note"}}}
    m = {"name": "zone-summary", "description": "Summarise zones in a box.", "license": "MIT",
         "tool": tool, "panel": PANEL}
    files = {"plugin.json": json.dumps(m).encode(), "tool.py": b"def run(args, files):\n    return {}\n",
             "tests.json": json.dumps([{"name": "runs", "args": {}, "files": {}, "expect": {}}]).encode()}
    checked = sp.check(files)
    assert checked["ok"], checked["issues"]
    kinds = {el["id"]: el.get("kind") for el in checked["panel"]["elements"] if el["type"] == "input"}
    assert kinds == {"radius": "number", "day": "date", "area": "area"}
