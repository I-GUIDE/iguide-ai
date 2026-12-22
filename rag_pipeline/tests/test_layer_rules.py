"""A user's layer management as a plugin: rules, declared as data, that the map applies to each
layer as it arrives (architecture stage 220; plugin-system-plan.md, frontend level 2).

The server's half is held here: the declaration is checked and normalised so the page applies only
what the host read, a package may be only rules (no code, no tests, nothing run), the card and the
listing carry the rules of the version the user installed, and the map plugin names the tool that
produced each layer, which a rule matches on. The page's half (matching, the actions a rule makes)
is `npm run check:layerrules`.
"""
from __future__ import annotations

import json

import pytest

from agent_runtime import catalogue, identity, sandboxed_plugins as sp, user_skills
from rag_pipeline.tests.moderation import listed

ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)
BOB = identity.User(id="http://cilogon.org/serverE/users/999999", role=4)

RULES = [{"when": {"tool": "overpass_search"}, "group": "OpenStreetMap", "hide_older": True},
         {"when": {"label": "buffer"}, "color": "orange", "opacity": 0.3}]


def package(rules=RULES, **manifest):
    m = {"name": "tidy-map", "description": "Groups OSM results and keeps only the newest visible.",
         "license": "MIT", "layer_rules": rules}
    m.update(manifest)
    return {"plugin.json": json.dumps(m).encode()}


@pytest.fixture(autouse=True)
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    (tmp_path / "work").mkdir()

    def never(*a, **k):
        raise AssertionError("rules are data the host reads: the sandbox must not be asked")

    monkeypatch.setattr(sp, "_executor", never)


def errors(files):
    return [i["message"] for i in sp.check(files)["issues"] if i["level"] == "error"]


def test_a_package_may_be_only_rules_and_they_are_normalised():
    checked = sp.check(package())
    assert checked["ok"], checked["issues"]
    assert checked["runs_code"] is False and checked["tool"] is None and checked["view"] is None
    assert checked["layer_rules"] == [
        {"when": {"tool": "overpass_search"}, "group": "OpenStreetMap", "hide_older": True},
        {"when": {"label": "buffer"}, "color": [234, 88, 12, 255], "opacity": 0.3}]


@pytest.mark.parametrize("rules,needle", [
    ("group them", "layer_rules must be a list"),
    ([], "1 to 20 rules"),
    ([{"group": "x"}] * 21, "1 to 20 rules"),
    ([{"when": {"tool": "x"}}], "rule 1 changes nothing"),
    ([{"when": {"name": "x"}, "group": "g"}], "rule 1: unknown condition name"),
    ([{"when": {"tool": "x"}, "group": "g", "delete": True}], "rule 1: unknown key delete"),
    ([{"group": "g", "color": "sparkly"}], "rule 1: color 'sparkly'"),
    ([{"group": "g", "opacity": 2}], "rule 1: opacity must be a number from 0 to 1"),
    ([{"group": "g", "hide_older": "yes"}], "rule 1: hide_older must be true or false"),
    ([{"group": " "}], "rule 1: group needs 1 to"),
    ([{"when": "overpass", "group": "g"}], "rule 1: when must be an object"),
])
def test_a_bad_rule_names_what_is_wrong(rules, needle):
    assert any(needle in e for e in errors(package(rules))), errors(package(rules))


def test_a_rule_with_no_condition_applies_to_every_layer():
    assert sp.check(package([{"hide_older": True}]))["layer_rules"] == [{"when": {}, "hide_older": True}]


def test_rules_are_kept_graded_as_checked_data_and_can_be_listed():
    record = user_skills.create(ALICE, package())
    assert record["verification"]["data_only"] is True and record["verification"]["grade"] == 2
    catalogue.ask(ALICE, record["id"])                      # data the host read is listable
    card = user_skills.view(record, ALICE)
    assert card["layerRules"][0]["group"] == "OpenStreetMap"


def test_the_listing_carries_the_rules_of_the_installed_version():
    """An edit does not move another user's install (stage 115), so the rules the page applies are
    read from the version installed, never the record's latest."""
    record = user_skills.create(ALICE, package())
    listed(ALICE, record["id"])
    user_skills.install(BOB, record["id"])
    user_skills.update(ALICE, record["id"], package([{"group": "Everything"}]))
    listed(ALICE, record["id"])
    bob = next(i for i in user_skills.list_for(BOB)["installed"] if i["id"] == record["id"])
    shown = user_skills.view(bob, BOB)
    assert shown["updateAvailable"] is True
    assert shown["layerRules"][0]["group"] == "OpenStreetMap", "the installed version's rules"
    alice = user_skills.view(user_skills.get(ALICE, record["id"]), ALICE)
    assert alice["layerRules"] == [{"when": {}, "group": "Everything"}], "the author's edit moved their own"


def test_a_plugin_without_rules_has_none():
    files = package()
    data = json.loads(files["plugin.json"])
    data.pop("layer_rules")
    data["view"] = {"title": "V", "capabilities": []}
    files = {"plugin.json": json.dumps(data).encode(), "view.html": b"<!doctype html><p>v</p>"}
    record = user_skills.create(ALICE, files)
    assert "layerRules" not in user_skills.view(record, ALICE)


def test_the_map_plugin_names_the_tool_that_made_each_layer(monkeypatch):
    from agent_runtime.plugins.packages import map as map_plugin
    from agent_runtime import streaming_trace

    sent = []
    monkeypatch.setattr(streaming_trace, "emit_trace_event", lambda kind, payload, **k: sent.append((kind, payload)))
    content = json.dumps({"ok": True, "map_layer": {"id": "lyr_1", "label": "Schools", "render": "points",
                                                    "url": "/agent/files/file_0123456789ab/download"}})
    map_plugin.deliver({"name": "overpass_search", "args": {}}, {"content": content}, None)
    layers = [p for k, p in sent if k == map_plugin.MAP_LAYER]
    assert layers and layers[0]["tool"] == "overpass_search"


def test_create_mode_tests_rules_as_data_and_submits_them():
    from agent_runtime import create_mode

    session = "conv::codeexec"
    create_mode._LAST_FAILURE.clear()
    t = {x.name: x for x in create_mode.make_create_tools(session)}
    call = lambda tool, **kw: json.loads(t[tool].invoke(kw))  # noqa: E731
    token = identity.set_user(ALICE)
    try:
        assert call("plugin_draft_start")["ok"]
        for path in list(call("plugin_draft_read").get("draft_files") or []):
            if path != "plugin.json":
                call("plugin_draft_write", path=path, content="")
        assert call("plugin_draft_write", path="plugin.json", content=package()["plugin.json"].decode())["ok"]
        tested = call("plugin_draft_test")
        assert tested["ok"] and tested["kind"] == "layer_rules", tested
        assert tested["layer_rules"][0]["group"] == "OpenStreetMap" and "view" not in tested["note"].lower()
    finally:
        identity.reset_user(token)
