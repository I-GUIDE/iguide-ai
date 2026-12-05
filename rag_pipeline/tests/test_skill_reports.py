"""Reports, the moderators' queue and the Verified badge (architecture stage 224; plugin-system-plan.md,
"The plugin gallery": "Any user can report a plugin. Reports go to moderators", and "Verified (a badge
on a public plugin) ... a moderator: role 3, Content moderator, or lower").

The rules under test:
- a signed-in user who can see a skill or plugin, and does not own it, may report it with a reason;
  one open report per user per item, a second replaces the first;
- the reporter's id is never stored or shown: the queue carries reasons and times only;
- only a moderator reads the queue and resolves it, by dismissing the reports or taking the item
  down; anyone else gets a 404, as for a takedown;
- a moderator verifies a public item at its current version: an edit, unlisting or a takedown ends
  the badge, so it never vouches for code the moderator did not see.
"""
from __future__ import annotations

import time

import jwt
import pytest

import api.server as server
from agent_runtime import identity, user_skills

SECRET = "s" * 64
COOKIE = "jwt-access-token-dev"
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
                "AGENT_MIN_ROLE", "AGENT_SKILLS_MODERATOR_ROLE"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path / "store"


def client_as(user_id=None, role=4):
    client = server.app.test_client()
    if user_id:
        token = jwt.encode({"id": user_id, "role": role, "exp": int(time.time()) + 3600},
                           SECRET, algorithm="HS256")
        client.set_cookie(COOKIE, token, domain="localhost")
    return client


def u(uid, role=4):
    return identity.User(id=uid, role=role)


MOD = u(MODERATOR, role=3)


def public_skill(text=SKILL_MD):
    record = user_skills.create(u(ALICE), user_skills.files_from_skill_md(text))
    user_skills.set_public(u(ALICE), record["id"], True)
    return record


# --- reporting ----------------------------------------------------------------------------------

def test_a_user_reports_a_public_skill_and_the_moderator_sees_the_reason():
    s = public_skill()
    res = client_as(BOB).post(f"/agent/skills/{s['id']}/report", json={"reason": "It claims to "
                                                                        "measure depth but only copies the DEM."})
    assert res.status_code == 200 and res.get_json()["reportedByMe"] is True
    queue = client_as(MODERATOR, role=3).get("/agent/skills/reports").get_json()["items"]
    assert [q["skill"]["id"] for q in queue] == [s["id"]]
    assert queue[0]["open"] == 1 and "copies the DEM" in queue[0]["reports"][0]["reason"]


def test_the_reporter_is_never_stored_or_shown(env):
    s = public_skill()
    user_skills.report(u(BOB), s["id"], "spam")
    stored = "".join(p.read_text() for p in env.rglob("*.json"))
    assert BOB not in stored
    queue = user_skills.reports_queue(MOD)
    assert set(queue[0]["reports"][0]) == {"reason", "at"}


@pytest.mark.parametrize("reason,needle", [("", "say why"), ("x" * 501, "500 characters")])
def test_a_report_needs_a_reason_of_a_sensible_length(reason, needle):
    s = public_skill()
    with pytest.raises(user_skills.Invalid) as err:
        user_skills.report(u(BOB), s["id"], reason)
    assert needle in str(err.value)


def test_the_owner_cannot_report_their_own_and_a_stranger_cannot_report_a_private_one():
    record = user_skills.create(u(ALICE), user_skills.files_from_skill_md(SKILL_MD))
    with pytest.raises(user_skills.NotFound):
        user_skills.report(u(BOB), record["id"], "spam")
    with pytest.raises(user_skills.Invalid) as err:
        user_skills.report(u(ALICE), record["id"], "spam")
    assert "your own" in str(err.value)


def test_reporting_needs_a_sign_in():
    s = public_skill()
    assert client_as().post(f"/agent/skills/{s['id']}/report", json={"reason": "spam"}).status_code == 403


def test_a_second_report_from_the_same_user_replaces_the_first():
    s = public_skill()
    user_skills.report(u(BOB), s["id"], "spam")
    user_skills.report(u(BOB), s["id"], "actually: it breaks on every county")
    user_skills.report(u(CAROL), s["id"], "spam")
    item = user_skills.reports_queue(MOD)[0]
    assert item["open"] == 2
    assert sorted(r["reason"] for r in item["reports"]) == ["actually: it breaks on every county", "spam"]


def test_a_reported_item_says_so_to_its_reporter_only():
    s = public_skill()
    user_skills.report(u(BOB), s["id"], "spam")
    record = user_skills.get(u(BOB), s["id"])
    assert user_skills.view(record, u(BOB))["reportedByMe"] is True
    assert user_skills.view(record, u(CAROL)).get("reportedByMe") is False
    assert "reportedByMe" not in user_skills.view(record, u(ALICE))


# --- the queue ----------------------------------------------------------------------------------

def test_only_a_moderator_reads_the_queue():
    s = public_skill()
    user_skills.report(u(BOB), s["id"], "spam")
    assert client_as(BOB).get("/agent/skills/reports").status_code == 404
    assert client_as().get("/agent/skills/reports").status_code in (403, 404)
    assert client_as(MODERATOR, role=3).get("/agent/skills/reports").status_code == 200


def test_the_listing_says_who_may_moderate():
    assert client_as(MODERATOR, role=3).get("/agent/skills").get_json()["canModerate"] is True
    assert client_as(BOB).get("/agent/skills").get_json()["canModerate"] is False


def test_dismissing_closes_the_reports_and_keeps_the_item_listed():
    s = public_skill()
    user_skills.report(u(BOB), s["id"], "spam")
    res = client_as(MODERATOR, role=3).post(f"/agent/skills/{s['id']}/reports/resolve",
                                           json={"action": "dismiss"})
    assert res.status_code == 200 and res.get_json()["closed"] == 1
    assert user_skills.reports_queue(MOD) == []
    assert [r["id"] for r in user_skills.list_for(u(CAROL))["market"]] == [s["id"]]


def test_taking_down_from_the_queue_removes_it_from_the_market():
    s = public_skill()
    user_skills.report(u(BOB), s["id"], "malware")
    out = user_skills.resolve_reports(MOD, s["id"], "takedown")
    assert out["takenDown"] is True and out["closed"] == 1
    assert user_skills.list_for(u(CAROL))["market"] == []
    assert user_skills.reports_queue(MOD) == []


def test_a_new_report_after_a_dismissal_opens_the_queue_again():
    s = public_skill()
    user_skills.report(u(BOB), s["id"], "spam")
    user_skills.resolve_reports(MOD, s["id"], "dismiss")
    user_skills.report(u(BOB), s["id"], "it changed and now it is wrong")
    assert user_skills.reports_queue(MOD)[0]["open"] == 1


def test_only_a_moderator_resolves_and_the_action_is_one_of_two():
    s = public_skill()
    user_skills.report(u(BOB), s["id"], "spam")
    with pytest.raises(user_skills.NotFound):
        user_skills.resolve_reports(u(BOB), s["id"], "dismiss")
    with pytest.raises(user_skills.Invalid):
        user_skills.resolve_reports(MOD, s["id"], "ban")


def test_the_queue_puts_the_most_reported_first():
    a = public_skill()
    b = public_skill(SKILL_MD.replace("flood-depth", "flood-extent"))
    user_skills.report(u(BOB), a["id"], "spam")
    user_skills.report(u(BOB), b["id"], "spam")
    user_skills.report(u(CAROL), b["id"], "spam")
    assert [q["skill"]["id"] for q in user_skills.reports_queue(MOD)] == [b["id"], a["id"]]


# --- verified -----------------------------------------------------------------------------------

def test_a_moderator_verifies_a_public_item_and_everyone_sees_the_badge():
    s = public_skill()
    assert client_as(BOB).post(f"/agent/skills/{s['id']}/verify").status_code == 404
    res = client_as(MODERATOR, role=3).post(f"/agent/skills/{s['id']}/verify")
    assert res.status_code == 200 and res.get_json()["verified"] is True
    market = client_as(CAROL).get("/agent/skills").get_json()["market"]
    assert market[0]["verified"] is True


def test_a_private_item_cannot_be_verified():
    record = user_skills.create(u(ALICE), user_skills.files_from_skill_md(SKILL_MD))
    with pytest.raises(user_skills.Invalid) as err:
        user_skills.set_verified(MOD, record["id"], True)
    assert "public" in str(err.value)


def test_an_edit_ends_the_badge():
    s = public_skill()
    user_skills.set_verified(MOD, s["id"], True)
    user_skills.update(u(ALICE), s["id"], user_skills.files_from_skill_md(SKILL_MD + "\n2. Then map it.\n"))
    record = user_skills.get(u(CAROL), s["id"])
    assert user_skills.view(record, u(CAROL))["verified"] is False


def test_unlisting_or_a_takedown_ends_the_badge():
    s = public_skill()
    user_skills.set_verified(MOD, s["id"], True)
    user_skills.set_public(u(ALICE), s["id"], False)
    user_skills.set_public(u(ALICE), s["id"], True)
    assert user_skills.view(user_skills.get(u(CAROL), s["id"]), u(CAROL))["verified"] is False
    user_skills.set_verified(MOD, s["id"], True)
    user_skills.set_taken_down(MOD, s["id"], True)
    user_skills.set_taken_down(MOD, s["id"], False)
    user_skills.set_public(u(ALICE), s["id"], True)
    assert user_skills.view(user_skills.get(u(CAROL), s["id"]), u(CAROL))["verified"] is False


def test_a_moderator_removes_the_badge():
    s = public_skill()
    user_skills.set_verified(MOD, s["id"], True)
    res = client_as(MODERATOR, role=3).delete(f"/agent/skills/{s['id']}/verify")
    assert res.status_code == 200 and res.get_json()["verified"] is False
