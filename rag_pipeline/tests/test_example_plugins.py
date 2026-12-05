"""An example names the plugins it needs, and opening it offers to install them (architecture stage
225; plugin-system-plan.md, "The plugin gallery": "An example can name the plugins it needs.
Running it offers to install them").

The rules under test:
- an example's definition may list skills, tools or subagents from the store by id, at most eight,
  each one its author can see when saving;
- the example's view resolves each for the viewer: its name, author and kind, and whether the
  viewer has it installed and on; one the viewer cannot see is only `available: false`, with no
  name, so a private item's name does not leak through an example;
- naming a plugin installs nothing: installing stays the viewer's own act;
- a copy keeps the ones the copier can see.
"""
from __future__ import annotations

import json
import time

import jwt
import pytest

import api.server as server
from agent_runtime import identity, user_examples, user_skills

SECRET = "s" * 64
COOKIE = "jwt-access-token-dev"
ALICE = "http://cilogon.org/serverE/users/137206"
BOB = "http://cilogon.org/serverE/users/999999"

SKILL_MD = """---
name: {name}
description: >
  Estimates flood depth over a county from a DEM. Use when the user asks
  for flood depth or inundation at a water level.
license: Apache-2.0
---
# Flood depth

1. Fetch a DEM with dem_for_region.
"""


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_SECRET", SECRET)
    monkeypatch.setenv("JWT_ACCESS_TOKEN_NAME", COOKIE)
    for var in ("DEMO_MODE", "AGENT_CHAT_API_KEY", "AGENT_TOKEN_STRICT", "AGENT_TOKEN_VERIFY",
                "AGENT_MIN_ROLE"):
        monkeypatch.delenv(var, raising=False)


def client_as(user_id, role=4):
    client = server.app.test_client()
    token = jwt.encode({"id": user_id, "role": role, "exp": int(time.time()) + 3600},
                       SECRET, algorithm="HS256")
    client.set_cookie(COOKIE, token, domain="localhost")
    return client


def u(uid):
    return identity.User(id=uid, role=4)


def skill(owner=ALICE, name="flood-depth", public=True):
    record = user_skills.create(u(owner), user_skills.files_from_skill_md(SKILL_MD.format(name=name)))
    if public:
        user_skills.set_public(u(owner), record["id"], True)
    return record


def definition(**over):
    return {"title": "Flood depth in Champaign County", "category": "Terrain",
            "steps": [{"label": "Depth", "prompt": "Estimate flood depth at 2 m over Champaign County."}],
            **over}


def test_an_example_names_the_plugins_it_needs_and_the_viewer_sees_whether_they_have_them():
    s = skill()
    ex = user_examples.create(u(ALICE), definition(plugins=[s["id"]]))
    user_examples.set_published(identity.User(id=ALICE, role=1), ex["id"], True)
    seen = user_examples.view(user_examples.get(u(BOB), ex["id"]), u(BOB))["plugins"]
    assert seen == [{"id": s["id"], "available": True, "name": "flood-depth", "kind": "skill",
                     "author": user_skills.view(s, u(BOB))["author"], "installed": False, "on": False}]
    user_skills.install(u(BOB), s["id"])
    seen = user_examples.view(user_examples.get(u(BOB), ex["id"]), u(BOB))["plugins"]
    assert seen[0]["installed"] is True and seen[0]["on"] is True
    user_skills.set_on(u(BOB), s["id"], False)
    assert user_examples.view(ex, u(BOB))["plugins"][0]["on"] is False


def test_naming_a_plugin_installs_nothing():
    s = skill()
    user_examples.create(u(ALICE), definition(plugins=[s["id"]]))
    assert user_skills.list_for(u(BOB))["installed"] == []


def test_the_author_may_name_only_plugins_they_can_see():
    private = skill(owner=BOB, public=False)
    with pytest.raises(user_examples.Invalid) as err:
        user_examples.create(u(ALICE), definition(plugins=[private["id"]]))
    assert private["id"] in str(err.value) and "can see" in str(err.value)


@pytest.mark.parametrize("plugins,needle", [
    ("sk_000000000000", "plugins must be a list"),
    (["not-an-id"], "not a plugin id"),
    ([f"sk_{n:012x}" for n in range(9)], "at most 8"),
])
def test_a_bad_plugin_list_is_refused_with_the_reason(plugins, needle):
    with pytest.raises(user_examples.Invalid) as err:
        user_examples.validate_definition(definition(plugins=plugins))
    assert needle in str(err.value)


def test_a_repeated_id_is_kept_once():
    s = skill()
    ex = user_examples.create(u(ALICE), definition(plugins=[s["id"], s["id"]]))
    assert ex["plugins"] == [s["id"]]


def test_a_plugin_the_viewer_cannot_see_is_named_to_nobody():
    """Alice names her own private tool; Bob, opening her shared example, learns only that it is
    there and not available to him."""
    own = skill(public=False, name="private-depth")
    ex = user_examples.create(u(ALICE), definition(plugins=[own["id"]]))
    user_examples.set_published(identity.User(id=ALICE, role=1), ex["id"], True)
    seen = user_examples.view(user_examples.get(u(BOB), ex["id"]), u(BOB))["plugins"]
    assert seen == [{"id": own["id"], "available": False}]
    assert "private-depth" not in json.dumps(user_examples.view(ex, u(BOB)))


def test_a_deleted_or_taken_down_plugin_becomes_unavailable():
    s = skill()
    ex = user_examples.create(u(ALICE), definition(plugins=[s["id"]]))
    user_skills.set_taken_down(identity.User(id="http://cilogon.org/serverE/users/3", role=3), s["id"], True)
    assert user_examples.view(ex, u(BOB))["plugins"] == [{"id": s["id"], "available": False}]
    user_skills.delete(u(ALICE), s["id"])
    assert user_examples.view(ex, u(ALICE))["plugins"] == [{"id": s["id"], "available": False}]


def test_an_example_without_plugins_says_so():
    ex = user_examples.create(u(ALICE), definition())
    assert user_examples.view(ex, u(ALICE))["plugins"] == []


def test_a_copy_keeps_the_plugins_the_copier_can_see():
    shown = skill()
    hidden = skill(public=False, name="private-depth")
    ex = user_examples.create(u(ALICE), definition(plugins=[shown["id"], hidden["id"]]))
    user_examples.set_published(identity.User(id=ALICE, role=1), ex["id"], True)
    copied = user_examples.copy(u(BOB), ex["id"])
    assert copied["plugins"] == [shown["id"]]


def test_the_route_takes_the_list_and_returns_it_resolved():
    s = skill()
    res = client_as(ALICE).post("/agent/examples", json=definition(plugins=[s["id"]]))
    assert res.status_code == 201, res.get_json()
    assert [p["name"] for p in res.get_json()["plugins"]] == ["flood-depth"]
    res = client_as(ALICE).put(f"/agent/examples/{res.get_json()['id']}",
                               json=definition(plugins=["sk_ffffffffffff"]))
    assert res.status_code == 400 and "sk_ffffffffffff" in res.get_json()["error"]
