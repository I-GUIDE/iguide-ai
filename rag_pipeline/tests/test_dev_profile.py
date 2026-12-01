"""The shared dev profile for the personal stores (architecture stage 126).

Under test: AGENT_DEV_USER applies only in local mode and in dev mode with the API key gate on,
never in token or demo mode, and refuses a malformed name; it owns the PERSONAL stores and is never
an identity, so conversations, files and thread scoping see nobody, as before; a signed-in user
always wins; the shared tool list is built as nobody; the routes and the turn use it.
"""
from __future__ import annotations

import json

import pytest

from agent_runtime import identity, plugin_prefs, plugins, rules, thread_scope, user_skills

ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv(identity.DEV_USER_ENV, "team")
    monkeypatch.delenv("AGENT_CHAT_API_KEY", raising=False)


@pytest.mark.parametrize("mode, key, name, expected", [
    ("local", "", "team", "dev:team"),
    ("dev", "k", "team", "dev:team"),
    ("dev", "", "team", None),              # the gate is off: a profile anyone could write to
    ("token", "k", "team", None),
    ("demo", "", "team", None),
    ("local", "", "Not A Name!", None),
    ("local", "", "", None),
])
def test_where_it_applies(monkeypatch, mode, key, name, expected):
    monkeypatch.setenv("AGENT_MODE", mode)
    monkeypatch.setenv("AGENT_CHAT_API_KEY", key)
    monkeypatch.setenv(identity.DEV_USER_ENV, name)
    got = identity.personal_user()
    assert (got.id if got else None) == expected
    if got:
        assert got.role == identity.DEV_USER_ROLE and not user_skills.is_moderator(got)


def test_it_is_never_an_identity():
    assert identity.personal_user().id == "dev:team"
    assert identity.current_user() is None and identity.current_user_id() is None
    assert thread_scope.scoped("t-1") == "t-1", "thread scoping still sees nobody"


def test_a_signed_in_user_wins_and_nobody_means_nobody():
    token = identity.set_user(ALICE)
    try:
        assert identity.personal_user() is ALICE
    finally:
        identity.reset_user(token)
    with identity.as_nobody():
        assert identity.personal_user() is None
    assert identity.personal_user().id == "dev:team"


def test_the_turn_uses_it():
    stand_in = identity.personal_user()
    rules.save_user_rules(stand_in.id, [{"id": "no-geocode", "kind": "tool", "tool": ["geocode_places"],
                                          "then": "deny", "reason": "team rule"}])
    assert any(r["id"] == "user:no-geocode" for r in rules.rules_for_turn())
    plugin_prefs.set_on(stand_in, "terrain", False)
    ctx = plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True)
    names = {t.name for t in plugins.registry().resolve_tools(ctx)}
    assert "dem_for_region" not in names and "geocode_places" in names


def test_the_routes_use_it_through_the_real_app():
    from api import server

    client = server.app.test_client()
    got = client.get("/agent/tool-switches").get_json()
    assert got["canEdit"] and got["standIn"] == "team"
    r = client.put("/agent/tool-switches/terrain", json={"on": False})
    assert r.status_code == 200 and r.get_json()["disabled"] == ["terrain"]
    listing = client.get("/agent/skills").get_json()
    assert listing["canCreate"] is True
