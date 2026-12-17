"""A user can ask how much of today's credit is left (stage 333).

`GET /agent/usage` signs the caller in as `/agent/chat/stream` does: the platform's token in token
mode (cookie or Bearer), then the same API-key gate. The answer is the caller's own, never another
user's, and needs no admin role.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import jwt
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import api.server as server  # noqa: E402
from agent_runtime import file_store  # noqa: E402
from agent_runtime import usage_limit as ul  # noqa: E402

SECRET = "s" * 64
COOKIE = "jwt-access-token-dev"
ALICE = "http://cilogon.org/serverE/users/1001"
BOB = "http://cilogon.org/serverE/users/1002"


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setattr(file_store, "storage_root", lambda: tmp_path)
    monkeypatch.setenv("JWT_ACCESS_TOKEN_SECRET", SECRET)
    monkeypatch.setenv("JWT_ACCESS_TOKEN_NAME", COOKIE)
    for name in ("AGENT_MODE", "DEMO_MODE", "AGENT_TOKEN_STRICT", "AGENT_CHAT_API_KEY",
                 "AGENT_DAILY_CREDIT_LIMIT", "AGENT_TOKEN_VERIFY"):
        monkeypatch.delenv(name, raising=False)


def _token(user_id, role=4, ttl=3600):
    return jwt.encode({"id": user_id, "role": role, "exp": int(time.time()) + ttl},
                      SECRET, algorithm="HS256")


def _get(cookie=None, headers=None):
    client = server.app.test_client()
    if cookie:
        client.set_cookie(COOKIE, cookie, domain="localhost")
    return client.get("/agent/usage", headers=headers or {})


def test_a_signed_in_user_sees_their_own_remaining_credit(monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "token")
    ul.record(ALICE, {"cost_coins": 1.25})
    ul.record(ALICE, {"cost_usd": 0.5})
    ul.record(BOB, {"cost_coins": 2.9})
    r = _get(cookie=_token(ALICE))
    assert r.status_code == 200
    body = r.get_json()
    assert body["limited"] is True and body["unit"] == "credits"
    assert body["limit"] == 3.0
    assert body["spent"] == pytest.approx(1.75)
    assert body["remaining"] == pytest.approx(1.25)
    assert body["resetsAt"] == ul.resets_at() and body["day"] == ul.today().isoformat()
    assert "userId" not in body and ALICE not in r.get_data(as_text=True)


def test_a_bearer_token_works_like_the_cookie(monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "token")
    ul.record(BOB, {"cost_coins": 2.9})
    body = _get(headers={"Authorization": f"Bearer {_token(BOB)}"}).get_json()
    assert body["remaining"] == pytest.approx(0.1)


def test_spent_past_the_limit_reads_zero_and_matches_the_chat_refusal(monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "token")
    ul.record(ALICE, {"cost_coins": 3.4})
    body = _get(cookie=_token(ALICE)).get_json()
    assert body["remaining"] == 0.0 and body["spent"] == pytest.approx(3.4)
    assert ul.refusal(ALICE) is not None


def test_an_admin_override_is_what_applies(monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "token")
    ul.set_override(ALICE, credits=10)
    ul.record(ALICE, {"cost_coins": 4})
    body = _get(cookie=_token(ALICE)).get_json()
    assert body["limit"] == 10.0 and body["remaining"] == pytest.approx(6.0)
    ul.set_override(ALICE, credits=ul.UNLIMITED)
    body = _get(cookie=_token(ALICE)).get_json()
    assert body["limited"] is False and body["limit"] is None and body["remaining"] is None
    assert body["spent"] == pytest.approx(4.0)


@pytest.mark.parametrize("cookie", [None, "expired", "forged", "low_role"])
def test_without_a_good_token_it_refuses_exactly_as_the_chat_does(monkeypatch, cookie):
    monkeypatch.setenv("AGENT_MODE", "token")
    value = {None: None, "expired": _token(ALICE, ttl=-60), "low_role": _token(ALICE, role=10),
             "forged": jwt.encode({"id": ALICE, "role": 4, "exp": int(time.time()) + 60},
                                  "x" * 64, algorithm="HS256")}[cookie]
    mine = _get(cookie=value)
    client = server.app.test_client()
    if value:
        client.set_cookie(COOKIE, value, domain="localhost")
    chat = client.post("/agent/chat/stream", json={"userQuery": "hi"})
    assert mine.status_code == chat.status_code and mine.status_code in (401, 403)
    assert mine.get_json() == chat.get_json()


def test_a_caller_identified_by_nobody_is_not_limited(monkeypatch):
    # Dev mode without a key: the chat limits nobody it cannot name, and this says the same.
    monkeypatch.setenv("AGENT_MODE", "dev")
    body = _get().get_json()
    assert body["limited"] is False and body["remaining"] is None and body["spent"] == 0.0


def test_the_service_key_gate_applies_as_on_the_chat(monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "dev")
    monkeypatch.setenv("AGENT_CHAT_API_KEY", "k" * 24)
    assert _get().status_code == 403
    r = _get(headers={"Authorization": "Bearer " + "k" * 24})
    assert r.status_code == 200 and r.get_json()["limited"] is False


def test_a_deployment_with_no_limit_reports_none(monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.setenv("AGENT_DAILY_CREDIT_LIMIT", "0")
    ul.record(ALICE, {"cost_coins": 1})
    body = _get(cookie=_token(ALICE)).get_json()
    assert body["limited"] is False and body["remaining"] is None


def test_remaining_never_raises_on_a_broken_ledger(monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "token")

    def boom(*a, **k):
        raise OSError("disk")
    monkeypatch.setattr(ul, "spent", boom)
    r = _get(cookie=_token(ALICE))
    assert r.status_code == 503 and "remaining" not in r.get_json()


def test_a_caller_the_gateway_forwarded_is_answered_without_a_token_here(monkeypatch):
    # G3d: the agent holds no signing secret and believes the caller the gateway signed in. The
    # boot-time hook that sets it from X-Iguide-Principal is test_gateway_secrets.py's; here the
    # caller it would set is put in place, and the route must read it through _require_user.
    from api import internal_routes

    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.delenv("JWT_ACCESS_TOKEN_SECRET")
    ul.record(ALICE, {"cost_coins": 1})
    from agent_runtime import identity
    caller = internal_routes.ForwardedCaller(identity.User(id=ALICE, role=4), key_checked=False)
    monkeypatch.setattr(internal_routes, "forwarded_caller", lambda: caller)
    r = _get()
    assert r.status_code == 200 and r.get_json()["remaining"] == pytest.approx(2.0)
