"""Who may do what in a deployment (architecture stage 365): agent_runtime/access.py, its two routes, and the
places that ask it.

The rules under test: a right comes by the platform's role or because an admin named the person, and naming
someone for anything lets them in; what a deployment gives to nobody is off for the named as well, and turning
sharing off withholds what was shared before; a setting or a list that cannot be read gives nothing; one
request per person, which naming them answers; and what is not open to someone is said, with who can open it.

Offline: the store is a temporary directory and identity is a locally signed JWT.
"""
from __future__ import annotations

import json
import runpy
import sys
import time
from pathlib import Path

import jwt
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import api.server as server  # noqa: E402
from agent_runtime import access, create_mode, identity, plugin_prefs, plugins, user_skills  # noqa: E402
from agent_runtime.plugins import profile  # noqa: E402
from rag_pipeline.tests.moderation import listed  # noqa: E402

SECRET = "s" * 64
COOKIE = "jwt-access-token-dev"

# Platform ids are URLs (AGENTS.md "Ownership"); single-token fixtures hide id-handling bugs.
ALICE = "http://cilogon.org/serverE/users/137206"
BOB = "http://cilogon.org/serverE/users/999999"
GUEST = "http://cilogon.org/serverE/users/424242"
ADMIN = "http://cilogon.org/serverE/users/1"

SKILL = "---\nname: flood-depth\ndescription: Flood depth over a county. Use for inundation at a level.\n---\nSteps.\n"
EXAMPLE = {"title": "Rates", "description": "By tract.", "category": "Hypothesis testing", "tags": [],
           "steps": [{"label": "Map it", "prompt": "Show the rate as a choropleth."}]}


@pytest.fixture(autouse=True)
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_SECRET", SECRET)
    monkeypatch.setenv("JWT_ACCESS_TOKEN_NAME", COOKIE)
    for var in ("DEMO_MODE", "AGENT_CHAT_API_KEY", "AGENT_TOKEN_STRICT", "AGENT_TOKEN_VERIFY", "AGENT_PROFILE",
                *access.RIGHTS.values()):
        monkeypatch.delenv(var, raising=False)
    return tmp_path / "store" / "access" / "people.json"


def user(uid=ALICE, role=4):
    return identity.User(id=uid, role=role)


def client_as(uid=None, role=4):
    client = server.app.test_client()
    if uid:
        client.set_cookie(COOKIE, jwt.encode({"id": uid, "role": role, "exp": int(time.time()) + 3600}, SECRET,
                                             algorithm="HS256"), domain="localhost")
    return client


def rights(who):
    return {right for right in access.RIGHTS if access.may(who, right)}


# --- who has a right -------------------------------------------------------------------------------

def test_a_deployment_that_says_nothing_is_as_it_was():
    assert rights(user(role=4)) == {"use", "create", "share"}
    assert rights(user(role=8)) == {"create", "share"}, "who may not use the agent is refused before anything else"
    assert rights(user(role=3)) == {"use", "create", "share", "moderate"}
    assert rights(None) == set() == rights(identity.User(id="", role=1))
    assert access.roles() == {"use": "contributor", "create": "everyone", "share": "everyone",
                              "moderate": "content moderator"}


def test_a_right_comes_by_role_or_by_name(monkeypatch):
    monkeypatch.setenv("AGENT_CREATE_ROLE", "2")
    assert "create" in rights(user(ADMIN, 2)) and "create" not in rights(user())
    access.name(ALICE, ["create"], "Alice, hydrology")
    assert "create" in rights(user()) and "create" not in rights(user(BOB))
    assert "moderate" not in rights(user()), "named for one thing, not for all"


def test_naming_someone_for_anything_lets_them_in():
    assert "use" not in rights(user(GUEST, 10))
    access.name(GUEST, ["moderate"])
    assert rights(user(GUEST, 10)) >= {"use", "moderate"}
    identity.authorize(user(GUEST, 10))
    with pytest.raises(identity.InsufficientRole):
        identity.authorize(user(GUEST, 10), required=2)   # which makes nobody an admin


def test_what_nobody_has_is_off_for_the_named_and_for_admins(monkeypatch):
    access.name(ALICE, ["share", "create"])
    monkeypatch.setenv("AGENT_SHARE_ROLE", "0")
    assert access.off("share") and "share" not in rights(user()) and "share" not in rights(user(ADMIN, 1))
    assert "create" in rights(user())


def test_a_setting_that_is_no_number_gives_the_right_to_nobody(monkeypatch):
    monkeypatch.setenv("AGENT_CREATE_ROLE", "admin")
    assert access.off("create") and "create" not in rights(user(ADMIN, 1))


def test_the_shared_dev_profile_has_what_a_developer_has(monkeypatch):
    monkeypatch.setenv("AGENT_CREATE_ROLE", "2")
    stand_in = identity.User(id="dev:team", role=4)
    assert identity.is_stand_in(stand_in)
    assert "create" in rights(stand_in) and "moderate" not in rights(stand_in)


def test_a_role_that_is_no_number_has_only_what_everyone_has():
    assert rights(identity.User(id=ALICE, role="1")) == {"create", "share"}


# --- the list --------------------------------------------------------------------------------------

def test_a_list_that_cannot_be_read_names_nobody_and_is_not_replaced(store, monkeypatch):
    monkeypatch.setenv("AGENT_CREATE_ROLE", "2")
    access.name(ALICE, ["create"])
    for broken in ("{not json", "[]"):
        store.write_text(broken)
        assert "create" not in rights(user())
        with pytest.raises(ValueError):
            access.name(BOB, ["use"])
        assert store.read_text() == broken, "a change would replace everyone in it"
        said = client_as(ADMIN, role=2).get("/agent/admin/people")
        assert said.status_code == 400 and "access/people.json" in said.get_json()["error"]


def test_a_person_has_one_request_and_naming_them_answers_it():
    guest = user(GUEST, 8)
    access.ask(guest, note="  Gus,\n hydrology  ")
    access.ask(guest, "create", "for my class")
    [row] = access.people()
    assert row["rights"] == [] and access.asked(GUEST) == "create"
    assert {k: row["asked"][k] for k in ("right", "note", "role")} == {"right": "create", "note": "for my class", "role": 8}
    assert "use" not in rights(guest), "asking gives nothing"
    access.name(GUEST, ["create"], "Gus", by=ADMIN)
    [row] = access.people()
    assert row["rights"] == ["create", "use"] and row["asked"] is None and row["note"] == "Gus"
    access.name(GUEST, [])
    assert access.people() == [] and "use" not in rights(guest)


def test_asking_for_more_keeps_what_one_has(monkeypatch):
    monkeypatch.setenv("AGENT_CREATE_ROLE", "2")
    guest = user(GUEST, 8)
    access.name(GUEST, ["use"], "Gus")
    access.ask(guest, "create")
    assert "use" in rights(guest) and access.people()[0]["note"] == "Gus"


def test_who_waits_longest_comes_first_and_then_the_named(monkeypatch):
    now = iter(range(100, 200))
    monkeypatch.setattr(access.time, "time", lambda: next(now))
    access.name(ALICE, ["use"], "Alice")
    access.ask(user(BOB, 8))
    access.ask(user(GUEST, 8))
    assert [p["id"] for p in access.people()] == [BOB, GUEST, ALICE]


def test_what_a_request_may_be(monkeypatch):
    monkeypatch.setenv("AGENT_SHARE_ROLE", "0")
    monkeypatch.setattr(access, "MAX_ASKING", 1)
    guest = user(GUEST, 8)
    for right, says in (("share", "switched off here"), ("everything", "rights are use")):
        with pytest.raises(access.AccessError, match=says):
            access.ask(guest, right)
    access.ask(guest, note="x" * 2000)
    assert len(access.people()[0]["asked"]["note"]) == access.NOTE_CHARS
    with pytest.raises(access.AccessError, match="Too many"):
        access.ask(user(BOB, 8))
    access.ask(guest, note="again")          # one who waits already takes no more room
    assert access.people()[0]["asked"]["note"] == "again"


@pytest.mark.parametrize("uid, named, says", [("", ["use"], "whose account"), (BOB, ["admin"], "rights are"),
                                              (BOB, [{"use": 1}], "rights are"), (BOB, [["use"]], "rights are")])
def test_naming_takes_an_account_and_known_rights(uid, named, says):
    with pytest.raises(access.AccessError, match=says):
        access.name(uid, named)
    assert access.people() == []


# --- the routes ------------------------------------------------------------------------------------

def test_someone_refused_asks_an_admin_lets_them_in_and_they_are_in():
    guest, admin = client_as(GUEST, role=8), client_as(ADMIN, role=2)
    assert guest.get("/agent/skills").status_code == 403
    who = guest.get("/agent/whoami").get_json()
    assert who["permitted"] is False and who["askedForAccess"] is False

    res = guest.post("/agent/access/requests", json={"note": "Gus, hydrology"})
    assert res.status_code == 201 and res.get_json() == {"permitted": False, "asked": True}
    assert guest.get("/agent/whoami").get_json()["askedForAccess"] is True

    [waiting] = admin.get("/agent/admin/people").get_json()["people"]
    assert waiting["id"] == GUEST and waiting["rights"] == []
    assert waiting["asked"]["note"] == "Gus, hydrology" and waiting["asked"]["roleName"] == "Trusted user"

    after = admin.put("/agent/admin/people", json={"id": GUEST, "rights": ["use"], "note": "Gus"})
    assert after.status_code == 200 and after.get_json()["people"][0]["asked"] is None
    who = guest.get("/agent/whoami").get_json()
    assert who["permitted"] is True and "askedForAccess" not in who
    assert guest.get("/agent/skills").status_code == 200
    assert guest.post("/agent/access/requests", json={}).get_json() == {"permitted": True, "asked": False}

    admin.put("/agent/admin/people", json={"id": GUEST, "rights": []})
    assert guest.get("/agent/skills").status_code == 403


def test_only_an_admin_sees_or_names_people():
    access.ask(user(GUEST, 8), note="Gus, hydrology")
    for client in (client_as(), client_as(ALICE, role=3), client_as(GUEST, role=8)):
        for res in (client.get("/agent/admin/people"), client.put("/agent/admin/people", json={"id": GUEST, "rights": ["use"]})):
            assert res.status_code == 403 and "Gus" not in res.get_data(as_text=True)
    assert access.named(GUEST) == frozenset()


def test_what_the_routes_refuse(monkeypatch):
    monkeypatch.setenv("AGENT_SHARE_ROLE", "0")
    admin, guest = client_as(ADMIN, role=1), client_as(GUEST, role=8)
    assert client_as().post("/agent/access/requests", json={}).get_json()["reason"] == "not_signed_in"
    for body in ({"id": GUEST}, {"id": GUEST, "rights": "use"}, {"id": GUEST, "rights": ["root"]}, {"rights": ["use"]}, None):
        assert admin.put("/agent/admin/people", json=body).status_code == 400, body
    off = guest.post("/agent/access/requests", json={"right": "share"})
    assert off.status_code == 409 and "switched off here" in off.get_json()["error"]
    assert guest.post("/agent/access/requests", json={"right": ["use"]}).status_code == 409
    monkeypatch.setenv("AGENT_MODE", "dev")
    nobody = guest.post("/agent/access/requests", json={})
    assert nobody.status_code == 403 and nobody.get_json()["reason"] == "no_identity_in_this_mode"


# --- what asks it ----------------------------------------------------------------------------------

def test_who_may_not_create_is_told_and_keeps_nothing(monkeypatch):
    monkeypatch.setenv("AGENT_CREATE_ROLE", "2")
    alice = client_as(ALICE)
    listing = alice.get("/agent/skills").get_json()
    assert listing["canCreate"] is False and listing["canShare"] is True and listing["asked"] == ""
    assert listing["notOpen"]["create"] == {"why": access.refusal("create"), "ask": True}
    refused = alice.post("/agent/skills", json={"skillMd": SKILL})
    assert refused.status_code == 403 and refused.get_json()["reason"] == "not_open_to_you"
    assert "An administrator can open it" in refused.get_json()["error"]
    monkeypatch.setattr("agent_runtime.skill_sources.fetch_skill", lambda *a, **k: pytest.fail("fetched for nobody"))
    assert alice.post("/agent/skills/github", json={"url": "https://github.com/a/b"}).status_code == 403

    alice.post("/agent/access/requests", json={"right": "create", "note": "for my class"})
    assert alice.get("/agent/skills").get_json()["asked"] == "create"
    access.name(ALICE, ["create"])
    listing = alice.get("/agent/skills").get_json()
    assert listing["canCreate"] is True and "create" not in listing["notOpen"] and listing["asked"] == ""
    made = alice.post("/agent/skills", json={"skillMd": SKILL})
    assert made.status_code == 201
    access.name(ALICE, ["use"])              # and not any more: what they have stays, unchanged
    change = {"skillMd": SKILL.replace("Steps.", "Other steps.")}
    assert alice.put(f"/agent/skills/{made.get_json()['id']}", json=change).status_code == 403
    assert [s["name"] for s in alice.get("/agent/skills").get_json()["mine"]] == ["flood-depth"]


def test_sharing_takes_the_right_and_unsharing_does_not(monkeypatch):
    alice = client_as(ALICE)
    skill = alice.post("/agent/skills", json={"skillMd": SKILL}).get_json()["id"]
    example = alice.post("/agent/examples", json=EXAMPLE).get_json()["id"]
    assert alice.post(f"/agent/skills/{skill}/share").status_code == 200
    assert alice.post(f"/agent/catalogue/{skill}/listing").status_code == 200
    assert alice.post(f"/agent/examples/{example}/share").status_code == 200
    assert alice.post(f"/agent/catalogue/{example}/listing").status_code == 200
    monkeypatch.setenv("AGENT_SHARE_ROLE", "2")
    assert alice.get("/agent/skills").get_json()["canShare"] is False
    assert alice.get("/agent/examples").get_json()["canShare"] is False
    for url in (f"/agent/skills/{skill}/share", f"/agent/catalogue/{skill}/listing",
                f"/agent/examples/{example}/share", f"/agent/catalogue/{example}/listing"):
        assert alice.post(url).status_code == 403, url
        assert alice.delete(url).status_code == 200, url
    access.name(ALICE, ["share"])
    assert alice.post(f"/agent/catalogue/{skill}/listing").status_code == 200


def test_turning_sharing_off_withholds_what_was_shared(monkeypatch):
    alice, bob = client_as(ALICE), client_as(BOB)
    skill = alice.post("/agent/skills", json={"skillMd": SKILL}).get_json()["id"]
    link = alice.post(f"/agent/skills/{skill}/share").get_json()["shareToken"]
    listed(user(ALICE), skill)
    bob.post(f"/agent/skills/{skill}/install")
    example = alice.post("/agent/examples", json=EXAMPLE).get_json()["id"]
    example_link = alice.post(f"/agent/examples/{example}/share").get_json()["shareToken"]
    bob.post("/agent/examples/open", json={"token": example_link})
    assert len(user_skills.installed_roots(user(BOB))) == 1

    monkeypatch.setenv("AGENT_SHARE_ROLE", "0")
    listing = bob.get("/agent/skills").get_json()
    assert listing["market"] == [] == listing["installed"]
    assert listing["notOpen"]["share"] == {"why": access.refusal("share"), "ask": False}
    assert user_skills.installed_roots(user(BOB)) == [], "nor is it in the turns of whoever installed it"
    assert bob.get(f"/agent/skills/{skill}").status_code == 404
    assert bob.post("/agent/skills/open", json={"token": link}).status_code == 404
    assert bob.get("/agent/examples").get_json()["shared"] == []
    assert bob.get(f"/agent/examples/{example}").status_code == 404
    assert bob.post("/agent/examples/open", json={"token": example_link}).status_code == 404
    assert [s["id"] for s in alice.get("/agent/skills").get_json()["mine"]] == [skill]
    assert len(user_skills.installed_roots(user())) == 1, "its owner keeps it"

    monkeypatch.delenv("AGENT_SHARE_ROLE")
    assert len(user_skills.installed_roots(user(BOB))) == 1, "turned on again, it is as it was"


def test_a_moderator_can_be_named(monkeypatch):
    alice, bob = client_as(ALICE), client_as(BOB)
    skill = alice.post("/agent/skills", json={"skillMd": SKILL}).get_json()["id"]
    waiting = {"action": "approve", "version": alice.post(f"/agent/catalogue/{skill}/listing").get_json()["version"]}
    assert bob.post(f"/agent/catalogue/{skill}/review", json=waiting).status_code == 404
    access.name(BOB, ["moderate"])
    assert bob.get("/agent/skills").get_json()["canModerate"] is True
    assert bob.post(f"/agent/catalogue/{skill}/review", json=waiting).status_code == 200


def test_create_mode_is_no_part_of_the_turns_of_someone_who_may_not_create(monkeypatch):
    monkeypatch.setenv("AGENT_CREATE_ROLE", "2")
    reg = plugins.registry()
    turn = plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True)

    def drafting(who):
        token, mode = identity.set_user(who), create_mode.set_on(True)
        try:
            return ({t.name for t in reg.resolve_tools(turn) if t.name.startswith("plugin_draft")},
                    "create_mode" in [pid for pid, _ in reg.prompt_sections(turn)])
        finally:
            create_mode.reset(mode)
            identity.reset_user(token)

    assert drafting(user(ADMIN, 2))[0] and drafting(user(ADMIN, 2))[1]
    assert drafting(user()) == (set(), False)
    alice = client_as(ALICE)
    got = alice.get("/agent/tool-switches").get_json()
    assert got["held"] == {"create_mode": access.refusal("create")} and "create_mode" in got["disabled"]
    alice.put("/agent/tool-switches/create_mode", json={"on": True})
    assert drafting(user()) == (set(), False), "whatever they switch"
    access.name(ALICE, ["create"])
    assert drafting(user())[0] and plugin_prefs.held(user()) == {}
    assert plugin_prefs.held(None) == {}, "nobody is not someone without a right"


# --- a deployment in which nobody signs in --------------------------------------------------------

@pytest.mark.parametrize("release", ["production", "beta"])
@pytest.mark.parametrize("mode, starts", [("token", True), ("local", True), ("dev", False), ("", False), ("demo", False)])
def test_a_release_starts_only_where_people_sign_in(monkeypatch, release, mode, starts):
    """Stage 379. Elsewhere nobody has a role, so whoever holds the API key would use it, whatever the profile says."""
    monkeypatch.setenv("AGENT_MODE", mode)
    if starts:
        access.check_mode(profile.load(release))
    else:
        with pytest.raises(profile.PluginError, match=f"the {release} profile .* AGENT_MODE=token"):
            access.check_mode(profile.load(release))


@pytest.mark.parametrize("ref", ["", "full", "prototype", '{"access": {"create": "admin", "share": "nobody"}}',
                                 '{"extends": "production", "access": {"use": "everyone"}}'])
def test_a_profile_that_keeps_nobody_out_starts_in_any_mode(monkeypatch, ref):
    """The other rights need an account, so without one nobody has them anyway."""
    monkeypatch.setenv("AGENT_MODE", "dev")
    access.check_mode(profile.load(ref) if ref else profile.NONE)


def test_the_server_asks_this_as_it_starts(monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "dev")
    monkeypatch.setattr(profile, "apply", lambda env=None: profile.load("production"))
    with pytest.raises(profile.PluginError, match="AGENT_MODE=token"):
        runpy.run_path(server.__file__)


def test_people_is_a_file_of_the_store_and_no_reader_sees_half_of_it(store):
    access.name(ALICE, ["use"], "Alice", by=ADMIN)
    assert json.loads(store.read_text())[ALICE] | {"at": 0} == {"rights": ["use"], "note": "Alice", "at": 0, "by": ADMIN}
    assert sorted(p.name for p in store.parent.iterdir()) == ["people.json", "people.lock"]
