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


def test_only_tool_plugins_are_switchable():
    ids = set(pp.switchable())
    assert "terrain" in ids and "geocode" in ids
    assert not ids & {"user_plugins", "create_mode"}, "switched elsewhere"
    assert not ids & {"rules", "stand_in_answer", "user_hooks"}, "guards and checks are not switchable"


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
