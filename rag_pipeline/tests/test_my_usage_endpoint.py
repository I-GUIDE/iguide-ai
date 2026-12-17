"""A signed-in user can read their own daily usage, and nobody else's (Stage 74.3)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import api.server as server  # noqa: E402
from agent_runtime import file_store, identity  # noqa: E402
from agent_runtime import usage_limit as ul  # noqa: E402

ALICE = "http://cilogon.org/serverE/users/1"
BOB = "http://cilogon.org/serverE/users/2"


@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    monkeypatch.setattr(file_store, "storage_root", lambda: tmp_path)
    monkeypatch.delenv("AGENT_DAILY_CREDIT_LIMIT", raising=False)


def _as(monkeypatch, user_id, role=4):
    user = identity.User(id=user_id, role=role) if user_id else None
    monkeypatch.setattr(server, "_require_user", lambda: user)
    return server.app.test_client()


def test_an_ordinary_user_sees_their_own_day(monkeypatch):
    ul.record(ALICE, {"cost_coins": 1.0})
    ul.record(ALICE, {"cost_usd": 0.5})
    r = _as(monkeypatch, ALICE).get("/agent/usage")
    body = r.get_json()
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert body["metered"] is True
    assert body["today"] == {"credits": 1.5, "coins": 1.0, "usd": 0.5, "turns": 2}
    assert body["limits"] == {"credits": 3.0} and body["remaining"] == {"credits": 1.5}
    assert [d["credits"] for d in body["recent"]] == [1.5] and body["resetsAt"]


def test_no_parameter_reaches_another_users_usage(monkeypatch):
    ul.record(BOB, {"cost_coins": 2.0})
    r = _as(monkeypatch, ALICE).get("/agent/usage", query_string={"userId": BOB, "user_id": BOB},
                                    headers={"X-User-Id": BOB})
    assert r.get_json()["today"]["credits"] == 0
    assert "cilogon" not in r.get_data(as_text=True)


def test_an_admins_override_is_the_limit_shown(monkeypatch):
    ul.record(ALICE, {"cost_coins": 4.0})
    client = _as(monkeypatch, ALICE)
    assert client.get("/agent/usage").get_json()["remaining"] == {"credits": 0.0}   # never negative
    ul.set_override(ALICE, credits=10)
    assert client.get("/agent/usage").get_json()["remaining"] == {"credits": 6.0}
    ul.set_override(ALICE, credits=ul.UNLIMITED)
    body = client.get("/agent/usage").get_json()
    assert body["limits"] == {"credits": None} and body["remaining"] == {"credits": None}


def test_a_caller_nobody_identifies_is_not_metered(monkeypatch):
    r = _as(monkeypatch, None).get("/agent/usage")
    assert r.status_code == 200 and r.get_json() == {"metered": False}


def test_signed_out_in_token_mode_is_told_to_sign_in(monkeypatch):
    """Through the real ``_require_user``, not a stub: no cookie and no key. 403, as every
    route answers it: 401 is kept for a token that expired and is worth refreshing."""
    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.setenv("AGENT_CHAT_API_KEY", "a-service-key")
    r = server.app.test_client().get("/agent/usage")
    assert r.status_code == 403 and r.get_json()["reason"] == "not_signed_in"
