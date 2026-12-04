"""Admin plugins in the Market, off until installed (architecture stage 182).

Under test: a built-in whose manifest says ``offer="install"`` is offered in the Market and not
switchable; it joins no one's turn until that user installs it, and leaves again on uninstall; an
uninstalled one takes no part at all (no tool, no guard); the shared catalog draws it as the
deployment has it whoever asks; the loop is told it can be installed, only where its gate is open;
the routes install, uninstall and refuse; an older prefs file with switches alone still reads.
"""
from __future__ import annotations

import json

import pytest
from flask import Flask

from agent_runtime import identity, plugin_prefs as pp, plugins
from agent_runtime.plugins.manifest import BOTH, Plugin, PluginError
from agent_runtime.plugins.packages import look_at_image as lai

ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)
BOB = identity.User(id="http://cilogon.org/serverE/users/999999", role=4)


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    # look_at_image's gate is Lumen being offered; open it, as on a dev deployment.
    monkeypatch.setattr(lai, "lumen_offered", lambda: True)


def _as(user):
    class _Ctx:
        def __enter__(self):
            self.token = identity.set_user(user)

        def __exit__(self, *exc):
            identity.reset_user(self.token)
    return _Ctx()


def tools_for(user):
    with _as(user):
        ctx = plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True)
        return {t.name for t in plugins.registry().resolve_tools(ctx)}


def test_look_at_image_is_offered_in_the_market_and_switchable_once_installed():
    """Stage 182 made uninstalling its only off switch. Stage 185 gives it the same switch as every
    other plugin, so it can be paused without losing the install; switched on, it still joins a
    turn only once installed (test_it_joins_a_users_turns_only_once_installed)."""
    assert plugins.registry().get("look_at_image").offer == "install"
    assert "look_at_image" in pp.installable()
    assert "look_at_image" in pp.switchable()
    assert "terrain" not in pp.installable(), "the built-ins as they were stay always on"


def test_an_offer_that_is_not_known_stops_the_boot():
    with pytest.raises(PluginError, match="offer must be one of"):
        Plugin(id="odd", peers=BOTH, order=1, offer="sometimes")


def test_it_joins_a_users_turns_only_once_installed():
    assert "look_at_image" not in tools_for(ALICE)
    assert "look_at_image" not in tools_for(None), "nobody has installed it"
    pp.set_installed(ALICE, "look_at_image", True)
    assert "look_at_image" in tools_for(ALICE)
    assert "look_at_image" not in tools_for(BOB), "another user has not"
    pp.set_installed(ALICE, "look_at_image", False)
    assert "look_at_image" not in tools_for(ALICE)


def test_an_uninstalled_plugin_takes_no_part_not_even_its_guard(monkeypatch):
    """A switch removes only tools; guards stay, as the deployment's policy. A Market plugin the
    user has not installed is not theirs at all, so its guard must not answer for them."""
    from agent_runtime.plugins.host import ASK, Decision, PluginRegistry

    def guard(call, ctx):
        return Decision(ASK, "the market plugin wants to be asked") if call["name"] == "x" else None

    reg = PluginRegistry([Plugin(id="market_guard", peers=BOTH, order=1, before_tool=guard,
                                 offer="install")])
    monkeypatch.setattr(pp, "installable", lambda: ["market_guard"])
    call = {"name": "x", "args": {}, "id": "c"}
    ctx = plugins.TurnContext(peer="analyze", thread_id="t")
    with _as(ALICE):
        assert reg.before_tool(call, ctx).verdict == "allow"
    pp.set_installed(ALICE, "market_guard", True)
    with _as(ALICE):
        assert reg.before_tool(call, ctx).verdict == "ask"


def test_the_shared_list_draws_it_as_the_deployment_has_it():
    from agent_runtime.plugins import catalog

    try:
        for user in (None, ALICE):
            with _as(user):
                rows = {r["id"]: r for r in catalog.describe(fresh=True)["plugins"]}
            row = rows["look_at_image"]
            assert row["offer"] == "install" and row["state"] == "on"
            assert row["tools"] == ["look_at_image"], "not 'binds no tool here' for nobody"
            assert rows["terrain"]["offer"] == "always"
    finally:
        catalog.clear_cache()


def test_the_loop_is_told_it_can_be_installed_where_its_gate_is_open(monkeypatch):
    ctx = plugins.TurnContext(peer="analyze", thread_id="t")
    with _as(ALICE):
        prompt = plugins.with_sections("BASE", ctx)
    assert prompt.startswith("BASE") and "look_at_image" in prompt and "Tools > Market" in prompt
    pp.set_installed(ALICE, "look_at_image", True)
    with _as(ALICE):
        assert "Tools > Market" not in plugins.with_sections("BASE", ctx), "installed: no note"
    pp.set_installed(ALICE, "look_at_image", False)
    monkeypatch.setattr(lai, "lumen_offered", lambda: False)
    with _as(ALICE):
        from agent_runtime.plugins.packages.tool_availability import not_installed_note

        assert "look_at_image" not in not_installed_note(ctx), "a closed gate is not pointed at"


def test_the_routes():
    from api.plugin_prefs_routes import make_blueprint

    app = Flask(__name__)
    app.register_blueprint(make_blueprint(lambda: (ALICE, None)))
    c = app.test_client()
    got = c.get("/agent/tool-switches").get_json()
    assert got["installed"] == [] and "look_at_image" in got["installable"]
    assert "disabled" in got and "switchable" in got, "the switch fields are unchanged"
    r = c.put("/agent/tool-installs/look_at_image", json={"installed": True})
    assert r.status_code == 200 and r.get_json()["installed"] == ["look_at_image"]
    bad = c.put("/agent/tool-installs/terrain", json={"installed": True})
    assert bad.status_code == 400 and "look_at_image" in bad.get_json()["error"]
    assert c.put("/agent/tool-installs/look_at_image", json={"installed": "yes"}).status_code == 400
    assert c.put("/agent/tool-installs/look_at_image", json={"installed": False}).get_json()["installed"] == []
    anon = Flask("anon")
    anon.register_blueprint(make_blueprint(lambda: (None, None)))
    assert anon.test_client().put("/agent/tool-installs/look_at_image",
                                  json={"installed": True}).status_code == 403


def test_switches_and_installs_share_one_file_and_an_older_file_still_reads(tmp_path):
    pp.set_on(ALICE, "terrain", False)
    pp.set_installed(ALICE, "look_at_image", True)
    assert pp.disabled(ALICE) == ["terrain"] and pp.installed(ALICE) == ["look_at_image"]
    pp.set_on(ALICE, "terrain", True)
    assert pp.installed(ALICE) == ["look_at_image"], "a switch does not drop an install"
    path = pp._path(ALICE.id)
    path.write_text(json.dumps({"disabled": ["terrain"]}), encoding="utf-8")   # before stage 182
    assert pp.disabled(ALICE) == ["terrain"] and pp.installed(ALICE) == []
