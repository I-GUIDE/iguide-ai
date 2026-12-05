"""Notices to an item's owner and to moderators (architecture stage 291; plugin-system-plan.md,
"Skills": "Not yet: notifying a moderator or an owner").

The rules under test:
- an owner gets a notice when a moderator takes their item down, restores it, verifies it or removes
  its badge, once per change, and nobody else gets it;
- a notice names the item and what happened, never who reported it or the reasons: those stay
  with the moderators (stage 224);
- a moderator's listing counts the items with open reports and the reports filed since they last
  read the queue; reading the queue sets that count back to zero;
- the owner marks notices read, one or all; another user cannot mark them;
- the listing carries both, so the page needs no second request.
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


def public_skill():
    record = user_skills.create(u(ALICE), user_skills.files_from_skill_md(SKILL_MD))
    user_skills.set_public(u(ALICE), record["id"], True)
    return record


def kinds(user):
    return [n["kind"] for n in user_skills.notices(user)["notices"]]


def test_a_takedown_from_the_queue_tells_the_owner_and_no_one_else():
    s = public_skill()
    user_skills.report(u(BOB), s["id"], "It only copies the DEM; secret reason 7731")
    user_skills.resolve_reports(MOD, s["id"], "takedown")
    [n] = user_skills.notices(u(ALICE))["notices"]
    assert n["kind"] == "taken_down" and n["skill"] == {"id": s["id"], "name": "flood-depth"}
    assert "after reports" in n["text"] and "flood-depth" in n["text"]
    assert user_skills.notices(u(BOB))["notices"] == [] and user_skills.notices(u(CAROL))["notices"] == []


def test_a_notice_never_carries_the_reporter_or_the_reasons(env):
    s = public_skill()
    user_skills.report(u(BOB), s["id"], "secret reason 7731")
    user_skills.resolve_reports(MOD, s["id"], "takedown")
    notice = user_skills.notices(u(ALICE))["notices"][0]
    assert "7731" not in repr(notice) and BOB not in repr(notice)
    files = list(env.rglob("notices/*.json"))
    assert len(files) == 1
    stored = files[0].read_text()
    assert "flood-depth" in stored                      # the file read is the notice itself
    assert "7731" not in stored and BOB not in stored and ALICE not in stored


def test_restore_verify_and_badge_removal_each_tell_the_owner_once():
    s = public_skill()
    user_skills.set_verified(MOD, s["id"], True)
    user_skills.set_verified(MOD, s["id"], True)          # no change, no second notice
    user_skills.set_verified(MOD, s["id"], False)
    user_skills.set_taken_down(MOD, s["id"], True)
    user_skills.set_taken_down(MOD, s["id"], True)        # already down
    user_skills.set_taken_down(MOD, s["id"], False)
    assert kinds(u(ALICE)) == ["restored", "taken_down", "badge_removed", "verified"]   # newest first
    restored = user_skills.notices(u(ALICE))["notices"][0]
    assert "list it again" in restored["text"]


def test_a_takedown_outside_the_queue_does_not_say_after_reports():
    s = public_skill()
    user_skills.set_taken_down(MOD, s["id"], True)
    assert "after reports" not in user_skills.notices(u(ALICE))["notices"][0]["text"]


def test_a_dismissal_tells_the_owner_nothing():
    s = public_skill()
    user_skills.report(u(BOB), s["id"], "spam")
    user_skills.resolve_reports(MOD, s["id"], "dismiss")
    assert user_skills.notices(u(ALICE)) ["notices"] == []


def test_the_owner_marks_one_or_all_read_and_another_user_cannot():
    s = public_skill()
    user_skills.set_verified(MOD, s["id"], True)
    user_skills.set_verified(MOD, s["id"], False)
    first, second = user_skills.notices(u(ALICE))["notices"]
    assert user_skills.mark_notices_read(u(BOB), [first["id"]]) == 0
    assert user_skills.mark_notices_read(u(ALICE), [first["id"]]) == 1
    out = user_skills.notices(u(ALICE))
    assert [n["id"] for n in out["notices"]] == [second["id"]] and out["unread"] == 1
    assert user_skills.mark_notices_read(u(ALICE)) == 1
    assert user_skills.notices(u(ALICE)) == {"notices": [], "unread": 0}


def test_a_moderator_sees_new_reports_until_they_read_the_queue():
    s = public_skill()
    assert user_skills.notices(MOD)["moderation"] == {"open": 0, "new": 0}
    user_skills.report(u(BOB), s["id"], "spam")
    user_skills.report(u(CAROL), s["id"], "broken")
    assert user_skills.notices(MOD)["moderation"] == {"open": 1, "new": 2}
    user_skills.reports_queue(MOD)
    assert user_skills.notices(MOD)["moderation"] == {"open": 1, "new": 0}
    assert "moderation" not in user_skills.notices(u(BOB))


def test_one_moderator_reading_the_queue_does_not_clear_anothers():
    s = public_skill()
    other = u("http://cilogon.org/serverE/users/2", role=2)
    user_skills.report(u(BOB), s["id"], "spam")
    user_skills.reports_queue(MOD)
    assert user_skills.notices(other)["moderation"]["new"] == 1


def test_no_one_signed_in_gets_nothing():
    assert user_skills.notices(None) == {"notices": [], "unread": 0}
    assert user_skills.mark_notices_read(None) == 0


def test_notices_are_bounded():
    s = public_skill()
    for _ in range(user_skills.NOTICES_KEPT // 2 + 3):
        user_skills.set_verified(MOD, s["id"], True)
        user_skills.set_verified(MOD, s["id"], False)
    assert len(user_skills.notices(u(ALICE))["notices"]) == user_skills.NOTICES_KEPT


def test_the_listing_carries_notices_and_moderation_and_the_route_marks_read():
    s = public_skill()
    user_skills.report(u(BOB), s["id"], "spam")
    user_skills.resolve_reports(MOD, s["id"], "takedown")
    listing = client_as(ALICE).get("/agent/skills").get_json()
    assert [n["kind"] for n in listing["notices"]] == ["taken_down"] and "moderation" not in listing
    assert client_as(MODERATOR, role=3).get("/agent/skills").get_json()["moderation"] == {"open": 0, "new": 0}
    res = client_as(ALICE).post("/agent/skills/notices/read", json={})
    assert res.status_code == 200 and res.get_json() == {"read": 1}
    assert client_as(ALICE).get("/agent/skills").get_json()["notices"] == []
    assert client_as().post("/agent/skills/notices/read", json={}).status_code in (401, 403)
