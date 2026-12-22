"""Skills users bring, make and share (plugin-system-plan.md, "Skills"; architecture stage 115).

The rules under test:
- only a signed-in user stores a skill, and it is installed for them;
- the host's checks (the Agent Skills format's rules) refuse a bad skill, with the reason;
- listed is not installed: a public skill is in nobody's turn until they install it;
- an install is pinned to a version, and an edit does not reach an installer until they reinstall;
- revoking a link, unlisting, deleting or a takedown removes the skill from installers' turns;
- every refusal of a skill the caller may not see is a 404;
- a shipped skill's name cannot be taken, and never loses to an installed one.

Offline: the store is a temporary directory and identity is a locally signed JWT, as in
``test_user_examples.py``.
"""
from __future__ import annotations

import io
import json
import sys
import time
import zipfile
from pathlib import Path

import jwt
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import api.server as server  # noqa: E402
from agent_runtime import identity, user_skills  # noqa: E402
from agent_runtime.skills import SkillRegistry  # noqa: E402
from rag_pipeline.tests.moderation import listed  # noqa: E402

SECRET = "s" * 64
COOKIE = "jwt-access-token-dev"

# Platform ids are URLs (AGENTS.md "Ownership"); single-token fixtures hide id-handling bugs.
ALICE = "http://cilogon.org/serverE/users/137206"
BOB = "http://cilogon.org/serverE/users/999999"
CAROL = "http://cilogon.org/serverE/users/424242"
MODERATOR = "http://cilogon.org/serverE/users/3"

SKILL_MD = """---
name: flood-depth
description: >
  Estimates flood depth over a county from a DEM. Use when the user asks
  for flood depth or inundation at a water level.
license: Apache-2.0
metadata:
  author: example-org
  version: "1.0"
---
# Flood depth

1. Fetch a DEM with dem_for_region.
2. Run scripts/depth.py on it.
"""


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_SECRET", SECRET)
    monkeypatch.setenv("JWT_ACCESS_TOKEN_NAME", COOKIE)
    for var in ("DEMO_MODE", "AGENT_CHAT_API_KEY", "AGENT_TOKEN_STRICT", "AGENT_TOKEN_VERIFY",
                "AGENT_MIN_ROLE", "AGENT_SKILLS_MAX_PER_USER", "AGENT_SKILLS_MAX_FILES",
                "AGENT_SKILLS_MAX_MB", "AGENT_SKILLS_MODERATOR_ROLE"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path / "store"


def client_as(user_id=None, role=4):
    client = server.app.test_client()
    if user_id:
        token = jwt.encode({"id": user_id, "role": role, "exp": int(time.time()) + 3600},
                           SECRET, algorithm="HS256")
        client.set_cookie(COOKIE, token, domain="localhost")
    return client


def zipped(files, top="flood-depth"):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, content in files.items():
            archive.writestr(f"{top}/{path}" if top else path, content)
    buffer.seek(0)
    return buffer


def upload(client, files=None, top="flood-depth", method="post", url="/agent/skills"):
    files = files or {"SKILL.md": SKILL_MD, "scripts/depth.py": "print(1)\n"}
    send = getattr(client, method)
    return send(url, data={"file": (zipped(files, top), "skill.zip")},
                content_type="multipart/form-data")


def made(client, **kw):
    res = upload(client, **kw)
    assert res.status_code == 201, res.get_json()
    return res.get_json()


def user(uid, role=4):
    return identity.User(id=uid, role=role)


def roots_for(uid):
    return user_skills.installed_roots(user(uid))


def names_in_turn(uid):
    return {s.name for s in SkillRegistry.discover(roots_for(uid)).list()}


# --- storing --------------------------------------------------------------------------------

def test_a_signed_in_user_stores_a_zipped_skill_and_has_it_installed():
    alice = client_as(ALICE)
    skill = made(alice)
    assert skill["name"] == "flood-depth" and skill["mine"] and skill["installed"]
    assert skill["visibility"] == "private" and skill["license"] == "Apache-2.0"
    assert {f["path"] for f in skill["files"]} == {"SKILL.md", "scripts/depth.py"}
    assert "Estimates flood depth" in skill["description"] and "# Flood depth" in skill["skillMd"]
    assert ALICE not in json.dumps(skill), "the owner's id never leaves the server"
    assert names_in_turn(ALICE) == {"flood-depth"}


def test_pasted_skill_md_is_a_skill_too():
    res = client_as(ALICE).post("/agent/skills", json={"skillMd": SKILL_MD})
    assert res.status_code == 201 and res.get_json()["files"] == [
        {"path": "SKILL.md", "bytes": len(SKILL_MD.encode())}]


def test_in_token_mode_an_anonymous_caller_is_refused_at_sign_in():
    res = client_as().post("/agent/skills", json={"skillMd": SKILL_MD})
    assert res.status_code == 403 and res.get_json()["reason"] == "not_signed_in"


def test_a_mode_that_identifies_nobody_sees_the_market_and_cannot_store(monkeypatch):
    skill = made(client_as(ALICE))
    listed(user(ALICE), skill["id"])
    monkeypatch.setenv("AGENT_MODE", "dev")
    res = client_as().post("/agent/skills", json={"skillMd": SKILL_MD})
    assert res.status_code == 403 and res.get_json()["reason"] == "skills_need_sign_in"
    listing = client_as().get("/agent/skills").get_json()
    assert listing["mine"] == [] and listing["canCreate"] is False
    assert [s["id"] for s in listing["market"]] == [skill["id"]]


@pytest.mark.parametrize("front,needle", [
    ("name: Flood_Depth\ndescription: x", "is not valid"),
    ("name: flood--depth\ndescription: x", "is not valid"),
    ("name: -flood\ndescription: x", "is not valid"),
    ("name: flood-depth", "no description"),
    ("name: flood-depth\ndescription: " + "x" * 1100, "allows 1024"),
    ("name: example-skill\ndescription: x", "ships"),
])
def test_the_checks_refuse_with_the_reason(front, needle):
    res = client_as(ALICE).post("/agent/skills", json={"skillMd": f"---\n{front}\n---\nBody\n"})
    assert res.status_code == 400, res.get_json()
    assert needle in res.get_json()["error"]
    assert any(i["level"] == "error" for i in res.get_json()["issues"])


def test_a_zip_without_skill_md_is_refused():
    res = upload(client_as(ALICE), files={"README.md": "no skill here"})
    assert res.status_code == 400 and "no SKILL.md" in res.get_json()["error"]


def test_hidden_files_and_traversal_in_a_zip_are_not_stored():
    files = {"SKILL.md": SKILL_MD, ".env": "SECRET=1", "../escape.txt": "x", "__MACOSX/._x": "x",
             "references/guide.md": "Read me."}
    skill = made(client_as(ALICE), files=files)
    assert {f["path"] for f in skill["files"]} == {"SKILL.md", "references/guide.md"}


def test_a_zip_with_the_files_at_its_top_level_works():
    skill = made(client_as(ALICE), files={"SKILL.md": SKILL_MD}, top=None)
    assert skill["name"] == "flood-depth"


def test_check_runs_without_storing_and_warns_about_unknown_tools():
    md = SKILL_MD.replace("license: Apache-2.0", "license: Apache-2.0\nallowed-tools: Bash(git:*) Read")
    res = client_as(ALICE).post("/agent/skills/check", json={"skillMd": md})
    body = res.get_json()
    assert body["ok"] is True
    assert any("Bash(git:*)" in i["message"] and i["level"] == "warning" for i in body["issues"])
    assert client_as(ALICE).get("/agent/skills").get_json()["mine"] == []


def test_the_same_owner_cannot_have_two_skills_of_one_name():
    alice = client_as(ALICE)
    made(alice)
    assert upload(alice).status_code == 409


# --- visibility and installs ----------------------------------------------------------------

def test_a_private_skill_is_a_404_to_everyone_else():
    skill = made(client_as(ALICE))
    bob = client_as(BOB)
    for res in (bob.get(f"/agent/skills/{skill['id']}"),
                bob.post(f"/agent/skills/{skill['id']}/install"),
                bob.get(f"/agent/skills/{skill['id']}/export"),
                bob.get(f"/agent/skills/{skill['id']}/files/SKILL.md"),
                bob.delete(f"/agent/skills/{skill['id']}"),
                bob.post(f"/agent/catalogue/{skill['id']}/listing")):
        assert res.status_code == 404, res.get_json()


def test_listed_is_not_installed():
    skill = made(client_as(ALICE))
    listed(user(ALICE), skill["id"])
    market = client_as(BOB).get("/agent/skills").get_json()["market"]
    assert [s["id"] for s in market] == [skill["id"]] and market[0]["installed"] is False
    assert names_in_turn(BOB) == set(), "public is not installed"
    assert client_as(BOB).post(f"/agent/skills/{skill['id']}/install").status_code == 200
    assert names_in_turn(BOB) == {"flood-depth"}
    listing = client_as(BOB).get("/agent/skills").get_json()
    assert [s["id"] for s in listing["installed"]] == [skill["id"]]


def test_an_install_is_pinned_and_an_edit_waits_for_the_installer():
    alice = client_as(ALICE)
    skill = made(alice)
    listed(user(ALICE), skill["id"])
    bob = client_as(BOB)
    bob.post(f"/agent/skills/{skill['id']}/install")
    first = skill["version"]
    edited = SKILL_MD.replace("Run scripts/depth.py", "Run scripts/depth.py with --fast")
    res = upload(alice, files={"SKILL.md": edited, "scripts/depth.py": "print(2)\n"},
                 method="put", url=f"/agent/skills/{skill['id']}")
    assert res.status_code == 200
    second = res.get_json()["version"]
    assert second != first
    assert bob.get(f"/agent/skills/{skill['id']}").get_json()["updateAvailable"] is False, "it waits for a moderator too"
    listed(user(ALICE), skill["id"])
    view = bob.get(f"/agent/skills/{skill['id']}").get_json()
    assert view["installedVersion"] == first and view["updateAvailable"] is True
    bob_root = roots_for(BOB)[0]
    assert bob_root.name == first, "Bob still runs the version he installed"
    assert "with --fast" not in (bob_root / "flood-depth" / "SKILL.md").read_text()
    assert roots_for(ALICE)[0].name == second, "the owner's own install follows their edit"
    bob.post(f"/agent/skills/{skill['id']}/install", json={})
    assert roots_for(BOB)[0].name == second


def test_a_link_reaches_signed_in_users_until_it_is_revoked():
    alice = client_as(ALICE)
    skill = made(alice)
    token = alice.post(f"/agent/skills/{skill['id']}/share").get_json()["shareToken"]
    carol = client_as(CAROL)
    assert carol.post("/agent/skills/open", json={"token": token}).status_code == 200
    assert carol.post(f"/agent/skills/{skill['id']}/install").status_code == 200
    assert names_in_turn(CAROL) == {"flood-depth"}
    assert client_as(BOB).get(f"/agent/skills/{skill['id']}").status_code == 404, "no link, no view"
    alice.delete(f"/agent/skills/{skill['id']}/share")
    assert names_in_turn(CAROL) == set(), "revoking the link takes it from the installer's turn"
    assert carol.get(f"/agent/skills/{skill['id']}").status_code == 404


def test_unlisting_and_deleting_remove_it_from_installers():
    alice = client_as(ALICE)
    skill = made(alice)
    listed(user(ALICE), skill["id"])
    client_as(BOB).post(f"/agent/skills/{skill['id']}/install")
    alice.delete(f"/agent/catalogue/{skill['id']}/listing")
    assert names_in_turn(BOB) == set()
    alice.post(f"/agent/catalogue/{skill['id']}/listing")
    assert names_in_turn(BOB) == {"flood-depth"}
    assert alice.delete(f"/agent/skills/{skill['id']}").status_code == 200
    assert names_in_turn(BOB) == set() and names_in_turn(ALICE) == set()


def test_a_moderator_takes_a_skill_down_from_everyone_but_its_owner():
    alice = client_as(ALICE)
    skill = made(alice)
    listed(user(ALICE), skill["id"])
    client_as(BOB).post(f"/agent/skills/{skill['id']}/install")
    down = f"/agent/catalogue/{skill['id']}/review", {"action": "take_down"}
    assert client_as(BOB).post(down[0], json=down[1]).status_code == 404
    res = client_as(MODERATOR, role=3).post(down[0], json=down[1])
    assert res.status_code == 200 and [r["id"] for r in res.get_json()["takenDown"]] == [skill["id"]]
    assert names_in_turn(BOB) == set()
    assert client_as(BOB).get("/agent/skills").get_json()["market"] == []
    assert alice.get(f"/agent/skills/{skill['id']}").get_json()["takenDown"] is True
    assert alice.post(f"/agent/catalogue/{skill['id']}/listing").status_code == 400


def test_two_installed_skills_cannot_share_a_name():
    a = made(client_as(ALICE))
    listed(user(ALICE), a["id"])
    made(client_as(BOB))
    res = client_as(BOB).post(f"/agent/skills/{a['id']}/install")
    assert res.status_code == 409 and "uninstall it first" in res.get_json()["error"]


def test_export_is_the_skill_directory_and_imports_back_unchanged():
    alice = client_as(ALICE)
    skill = made(alice)
    res = alice.get(f"/agent/skills/{skill['id']}/export")
    assert res.status_code == 200 and res.mimetype == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(res.data)).namelist()
    assert sorted(names) == ["flood-depth/SKILL.md", "flood-depth/scripts/depth.py"]
    again = user_skills.files_from_zip(io.BytesIO(res.data))
    assert user_skills.content_version(again) == skill["version"], "a round trip keeps the version"


def test_a_skill_file_reads_back_as_text():
    alice = client_as(ALICE)
    skill = made(alice)
    res = alice.get(f"/agent/skills/{skill['id']}/files/scripts/depth.py")
    assert res.status_code == 200 and res.get_data(as_text=True) == "print(1)\n"
    assert alice.get(f"/agent/skills/{skill['id']}/files/../../defs").status_code == 404


# --- the turn -------------------------------------------------------------------------------

def test_the_skills_plugin_offers_installed_skills_in_the_owners_turn_only():
    from agent_runtime import plugins

    made(client_as(ALICE))

    def skill_names(uid):
        token = identity.set_user(user(uid) if uid else None)
        try:
            tools = plugins.registry().get("skills").tools(
                plugins.TurnContext(peer="analyze", thread_id="t", code_exec=False))
        finally:
            identity.reset_user(token)
        load = next(t for t in tools if t.name == "load_skill")
        return load.description

    assert "flood-depth" in skill_names(ALICE)
    assert "flood-depth" not in skill_names(BOB)
    assert "flood-depth" not in skill_names(None)
    assert "example-skill" in skill_names(ALICE), "the shipped skills are still there"


def test_a_shipped_skill_wins_over_an_installed_one_of_the_same_name(monkeypatch, tmp_path):
    """The store refuses shipped names; this holds even if a shipped skill takes the name later."""
    from agent_runtime import plugins

    made(client_as(ALICE))
    shipped = tmp_path / "shipped" / "flood-depth"
    shipped.mkdir(parents=True)
    (shipped / "SKILL.md").write_text("---\nname: flood-depth\ndescription: SHIPPED copy.\n---\nx\n")
    monkeypatch.setenv("AGENT_SKILL_PATHS", str(tmp_path / "shipped"))
    token = identity.set_user(user(ALICE))
    try:
        tools = plugins.registry().get("skills").tools(
            plugins.TurnContext(peer="analyze", thread_id="t", code_exec=False))
    finally:
        identity.reset_user(token)
    load = next(t for t in tools if t.name == "load_skill")
    assert "SHIPPED copy." in load.description and "Estimates flood depth" not in load.description


# --- the on/off switch on an installed item (stage 185) ---------------------------------------

def test_an_installed_skill_switched_off_leaves_the_turn_and_stays_installed():
    alice = client_as(ALICE)
    skill = made(alice)
    res = alice.put(f"/agent/skills/{skill['id']}/switch", json={"on": False})
    assert res.status_code == 200, res.get_json()
    got = res.get_json()
    assert got["installed"] is True and got["on"] is False
    assert names_in_turn(ALICE) == set(), "off is out of the turn"
    assert alice.get("/agent/skills").get_json()["mine"][0]["on"] is False
    alice.put(f"/agent/skills/{skill['id']}/switch", json={"on": True})
    assert names_in_turn(ALICE) == {"flood-depth"}


def test_an_update_keeps_the_switch_where_the_user_left_it():
    alice = client_as(ALICE)
    skill = made(alice)
    alice.put(f"/agent/skills/{skill['id']}/switch", json={"on": False})
    alice.post(f"/agent/skills/{skill['id']}/install", json={})
    assert alice.get(f"/agent/skills/{skill['id']}").get_json()["on"] is False
    assert names_in_turn(ALICE) == set()


def test_the_switch_refuses_what_is_not_installed_and_a_bad_body():
    alice = client_as(ALICE)
    skill = made(alice)
    assert alice.put(f"/agent/skills/{skill['id']}/switch", json={"on": "no"}).status_code == 400
    alice.delete(f"/agent/skills/{skill['id']}/install")
    res = alice.put(f"/agent/skills/{skill['id']}/switch", json={"on": False})
    assert res.status_code == 409 and "install" in res.get_json()["error"]


def test_a_switched_off_item_is_left_out_of_every_reader(monkeypatch):
    alice = client_as(ALICE)
    skill = made(alice)
    user_skills.set_on(user(ALICE), skill["id"], False)
    entries = user_skills._installs(ALICE)
    assert entries and entries[0]["off"] is True
    for reader in (user_skills.installed_roots, user_skills.installed_agents,
                   user_skills.installed_plugins):
        assert reader(user(ALICE)) == []
    assert user_skills.has_installed_plugins(user(ALICE)) is False


# --- allowed-tools binds nothing (stage 245) -------------------------------------------------

def _turn_tools(uid):
    from agent_runtime import plugins

    token = identity.set_user(user(uid))
    try:
        ctx = plugins.TurnContext(peer="analyze", thread_id="conv-allowed", unified=True)
        return sorted(t.name for t in plugins.registry().resolve_tools(ctx))
    finally:
        identity.reset_user(token)


def test_allowed_tools_naming_an_unbound_tool_changes_nothing_the_turn_binds():
    """plugin-system-plan.md, Skills, "Done when": "`allowed-tools` naming a tool that is not bound
    changes nothing the turn binds". The same skill with and without the field, both installed:
    the turn's tool list is the same, and the field reaches the model only as text in what
    load_skill returns."""
    plain = {"SKILL.md": SKILL_MD.encode(), "scripts/depth.py": b"print(1)\n"}
    asking = dict(plain)
    asking["SKILL.md"] = SKILL_MD.replace(
        "license: Apache-2.0\n",
        "license: Apache-2.0\nallowed-tools: Bash(git:*) launch_rockets dem_for_region\n").encode()
    user_skills.create(user(ALICE), plain)
    user_skills.create(user(BOB), asking)
    alice, bob = _turn_tools(ALICE), _turn_tools(BOB)
    assert alice == bob, set(alice) ^ set(bob)
    assert "launch_rockets" not in bob and not [n for n in bob if n.lower().startswith("bash")]
    loaded = [s for s in SkillRegistry.discover(roots_for(BOB)).list() if s.name == "flood-depth"]
    assert loaded and "launch_rockets" in loaded[0].allowed_tools, "kept as the skill's own text"


def test_a_field_outside_the_format_is_a_warning_that_says_where_it_goes():
    """The store accepted `tags:` silently, and its export then failed `skills-ref validate`
    (stage 247). A warning, because the skill still works here."""
    tagged = SKILL_MD.replace("license: Apache-2.0\n", "license: Apache-2.0\ntags: [a, b]\n")
    result = user_skills.check({"SKILL.md": tagged.encode()})
    assert result["ok"]
    warned = [i["message"] for i in result["issues"] if i["level"] == "warning"]
    assert any("(tags)" in m and "metadata" in m for m in warned), result["issues"]
    clean = user_skills.check({"SKILL.md": SKILL_MD.encode()})
    assert not [i for i in clean["issues"] if "does not define" in i["message"]]


def test_an_exported_skill_s_directory_is_named_for_the_skill():
    """The validator wants the directory to be the skill's name; the export's top folder is."""
    alice = client_as(ALICE)
    skill = made(alice, top="renamed-on-disk")
    names = zipfile.ZipFile(io.BytesIO(alice.get(f"/agent/skills/{skill['id']}/export").data)).namelist()
    assert {n.split("/")[0] for n in names} == {"flood-depth"}
