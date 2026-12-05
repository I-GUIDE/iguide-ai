"""A user's on/off switches on built-in tools (architecture stage 125).

Under test: only plugins that bind tools can be switched, and not the ones switched elsewhere
(user_plugins, create_mode); a switched-off plugin's tools leave that user's turns and no one
else's; its guards keep running; nobody signed in cannot switch; unknown ids are refused with the
ones that can be switched; the routes report and change it.
"""
from __future__ import annotations

import pytest
from flask import Flask

from agent_runtime import identity, plugin_prefs as pp, plugins

ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)
BOB = identity.User(id="http://cilogon.org/serverE/users/999999", role=4)


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))


def tools_for(user):
    token = identity.set_user(user)
    try:
        ctx = plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True)
        return {t.name for t in plugins.registry().resolve_tools(ctx)}
    finally:
        identity.reset_user(token)


def test_what_only_changes_the_users_own_turns_is_theirs_to_switch():
    """Stage 185: one rule for every built-in. Tools, create mode and the helpers that only shape
    the user's own turns can be switched; guards and checks are the deployment's. user_plugins
    binds the user's own tools, each of which has its own switch."""
    ids = set(pp.switchable())
    assert {"terrain", "geocode", "create_mode"} <= ids
    assert {"context_overflow", "repeated_failure", "unreachable_services"} <= ids, "helpers"
    assert "look_at_image" in ids, "a Market built-in, once installed"
    assert not ids & {"rules", "stand_in_answer", "user_hooks", "map"}, "guards and checks"
    assert "user_plugins" not in ids, "each of the user's own tools is switched on its own"
    assert set(pp.always_on()) == {"rules", "stand_in_answer", "user_hooks", "map",
                                 "tool_availability", "egress_sources"}


def test_switching_off_removes_its_tools_for_that_user_only():
    reg = plugins.registry()
    terrain_tools = {t.name for t in reg.get("terrain").tools(
        plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True))}
    assert terrain_tools and terrain_tools <= tools_for(ALICE)
    pp.set_on(ALICE, "terrain", False)
    assert not terrain_tools & tools_for(ALICE)
    assert terrain_tools <= tools_for(BOB), "another user keeps them"
    assert terrain_tools <= tools_for(None), "nobody signed in keeps them"
    pp.set_on(ALICE, "terrain", True)
    assert terrain_tools <= tools_for(ALICE)


def test_guards_keep_running_when_tools_are_off():
    """compute_env binds request_network_host and also guards it. Switching the plugin off removes
    the tool; its guard is a policy and still answers."""
    pp.set_on(ALICE, "compute_env", False)
    token = identity.set_user(ALICE)
    try:
        d = plugins.registry().before_tool({"name": "request_network_host", "args": {"host": "x.org"}, "id": "c"},
                                           plugins.TurnContext(peer="analyze", thread_id="t"))
    finally:
        identity.reset_user(token)
    assert d.verdict == "ask"


def test_refusals():
    with pytest.raises(pp.PrefsError, match="sign in"):
        pp.save(None, ["terrain"])
    with pytest.raises(pp.PrefsError, match="these can:"):
        pp.save(ALICE, ["rules"])
    with pytest.raises(pp.PrefsError, match="list"):
        pp.save(ALICE, "terrain")


def test_the_routes():
    from api.plugin_prefs_routes import make_blueprint

    app = Flask(__name__)
    app.register_blueprint(make_blueprint(lambda: (ALICE, None)))
    c = app.test_client()
    got = c.get("/agent/tool-switches").get_json()
    assert got["disabled"] == [] and "terrain" in got["switchable"] and got["canEdit"]
    r = c.put("/agent/tool-switches/terrain", json={"on": False})
    assert r.status_code == 200 and r.get_json()["disabled"] == ["terrain"]
    assert c.put("/agent/tool-switches/rules", json={"on": False}).status_code == 400
    assert c.put("/agent/tool-switches/terrain", json={"on": "no"}).status_code == 400
    anon = Flask("anon")
    anon.register_blueprint(make_blueprint(lambda: (None, None)))
    assert anon.test_client().put("/agent/tool-switches/terrain", json={"on": False}).status_code == 403


def test_the_shared_list_describes_the_deployment_not_the_caller():
    """The plugin list is cached for everyone. Built inside a request whose user switched terrain
    off, it said "binds no tool here" for terrain to every caller."""
    from agent_runtime.plugins import catalog

    pp.set_on(ALICE, "terrain", False)
    token = identity.set_user(ALICE)
    try:
        rows = {r["id"]: r for r in catalog.describe(fresh=True)["plugins"]}
    finally:
        identity.reset_user(token)
        catalog.clear_cache()
    assert rows["terrain"]["state"] == "on" and rows["terrain"]["tools"]


def test_the_single_loop_is_told_what_the_user_switched_off():
    from agent_runtime import single_loop

    from agent_runtime import plugins

    turn = plugins.TurnContext(peer="analyze", thread_id="t")
    token = identity.set_user(ALICE)
    try:
        assert "switched off" not in single_loop.system_prompt(turn)
        pp.set_on(ALICE, "terrain", False)
        text = single_loop.system_prompt(turn)
    finally:
        identity.reset_user(token)
    assert "switched off these built-in tools" in text and "terrain (" in text
    assert "Tools > Installed > Built-in tools" in text


def test_create_mode_switched_off_binds_nothing_and_says_nothing():
    from agent_runtime import create_mode

    reg = plugins.registry()
    ctx = plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True)
    token, mode = identity.set_user(ALICE), create_mode.set_on(True)
    try:
        assert reg.get("create_mode").when(ctx), "the gate is open for this test"
        draft = {t.name for t in reg.get("create_mode").tools(ctx)}
        assert draft and draft <= {t.name for t in reg.resolve_tools(ctx)}
        assert "create_mode" in [pid for pid, _ in reg.prompt_sections(ctx)]
        pp.set_on(ALICE, "create_mode", False)
        assert not draft & {t.name for t in reg.resolve_tools(ctx)}
        assert "create_mode" not in [pid for pid, _ in reg.prompt_sections(ctx)]
    finally:
        create_mode.reset(mode)
        identity.reset_user(token)


def test_an_installed_market_plugin_can_be_switched_off_and_stays_installed():
    pp.set_installed(ALICE, "look_at_image", True)
    pp.set_on(ALICE, "look_at_image", False)
    assert pp.installed(ALICE) == ["look_at_image"]
    token = identity.set_user(ALICE)
    try:
        assert "look_at_image" in pp.off_for_turn()
        pp.set_on(ALICE, "look_at_image", True)
        assert "look_at_image" not in pp.off_for_turn()
    finally:
        identity.reset_user(token)


def test_a_helper_switched_off_adds_no_note():
    reg = plugins.registry()
    ctx = plugins.TurnContext(peer="analyze", thread_id="t")
    token = identity.set_user(ALICE)
    try:
        pp.set_on(ALICE, "repeated_failure", False)
        assert "repeated_failure" in pp.off_for_turn()
        notes = reg.result_notes({"name": "x", "args": {}, "id": "c"},
                                 {"content": "{}", "status": "error"}, ctx)
        assert all(pid != "repeated_failure" for pid, _ in notes)
    finally:
        identity.reset_user(token)


def test_the_view_lists_what_stays_on_and_why():
    from api.plugin_prefs_routes import make_blueprint

    app = Flask(__name__)
    app.register_blueprint(make_blueprint(lambda: (ALICE, None)))
    got = app.test_client().get("/agent/tool-switches").get_json()
    assert "create_mode" in got["switchable"] and "repeated_failure" in got["switchable"]
    assert set(got["alwaysOn"]) == {"rules", "stand_in_answer", "user_hooks", "map",
                                   "tool_availability", "egress_sources"}
    assert all(isinstance(why, str) and why for why in got["alwaysOn"].values())
    r = app.test_client().put("/agent/tool-switches/create_mode", json={"on": False})
    assert r.status_code == 200 and "create_mode" in r.get_json()["disabled"]
