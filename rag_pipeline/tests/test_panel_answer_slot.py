"""A panel as a block under an answer (architecture stage 229; plugin-system-plan.md, frontend
level 1, "Where a panel goes: ... a block under an answer").

Under test: the declaration. `slot: "answer"` is the fourth place a declared panel may go. The page
draws it under each answer of a turn in which one of its plugin's tools returned a result, its
tables filled from that turn's results, and saves it with the message. It is never opened from the
Tools tab. A user's answer panel shows a result of the plugin's own tool, so a plugin with no tool
cannot declare one, and a table in it may name only that tool. The page's half is
`npm run check:panels` (`addAnswerResult`, `answerBlocksOf`, `panelPlace`).
"""
from __future__ import annotations

import json

import pytest

from agent_runtime import sandboxed_plugins as sp
from agent_runtime.plugins.manifest import PANEL_SLOTS, PluginError, validate_panel

TOOL = {"name": "zone_means", "description": "Mean elevation per zone of a polygon layer.",
        "parameters": {"layer": {"type": "file", "description": "the zones"}}}

PANEL = {"title": "Zone summary", "slot": "answer", "elements": [
    {"type": "table", "tool": "zone_means", "rows": "zones",
     "columns": [{"key": "name", "label": "Zone"}, {"key": "mean_m", "label": "Mean (m)"}]},
    {"type": "button", "label": "Explain the highest", "action": "prompt",
     "template": "Why is the highest zone so high?"}]}


def manifest(**over):
    return {"name": "zone-means", "description": "Mean elevation per zone.", "license": "MIT",
            "tool": TOOL, "panel": PANEL, **over}


def package(m):
    return {"plugin.json": json.dumps(m).encode(), "tool.py": b"def run(args, files):\n    return {}\n",
            "tests.json": json.dumps([{"name": "runs", "args": {}, "files": {}, "expect": {}}]).encode()}


def test_a_panel_may_sit_under_an_answer():
    assert PANEL_SLOTS == {"composer", "sidebar", "map", "answer"}
    validate_panel("p", PANEL)


def test_a_slot_outside_the_four_is_refused():
    with pytest.raises(PluginError) as err:
        validate_panel("p", {**PANEL, "slot": "footer"})
    assert "slot must be one of ['answer', 'composer', 'map', 'sidebar']" in str(err.value)


def test_a_user_s_plugin_declares_one_over_its_own_tool():
    checked = sp.check(package(manifest()))
    assert checked["ok"], checked["issues"]
    assert checked["panel"]["slot"] == "answer"


def test_a_plugin_with_no_tool_cannot_put_a_panel_under_an_answer():
    m = manifest(panel={**PANEL, "elements": [{"type": "text", "text": "Hello"}]})
    del m["tool"]
    issues = [i["message"] for i in sp.check({"plugin.json": json.dumps(m).encode()})["issues"]]
    assert any("under an answer" in i and "has no tool" in i for i in issues), issues


def test_a_table_under_an_answer_names_only_the_plugin_s_own_tool():
    other = {**PANEL, "elements": [{**PANEL["elements"][0], "tool": "web_search"}]}
    issues = [i["message"] for i in sp.check(package(manifest(panel=other)))["issues"]]
    assert any("web_search" in i and "not this plugin's tool" in i for i in issues), issues


def test_a_panel_elsewhere_keeps_the_old_rules():
    """A table in a composer panel was never limited to the plugin's own tool by this check (stage
    223 fills it from a tool button, which is); the new rule is for the answer slot only."""
    composer = {**PANEL, "slot": "composer", "elements": [PANEL["elements"][1]]}
    m = manifest(panel=composer)
    del m["tool"]
    assert sp.check({"plugin.json": json.dumps(m).encode()})["ok"]
