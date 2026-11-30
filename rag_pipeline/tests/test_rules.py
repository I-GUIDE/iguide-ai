"""Rules written as data (architecture stage 119).

Under test: validation names the problem; a rule only restricts (no verdict permits); conditions
on arguments, including a missing one and a URL's host; the most restrictive matching rule wins;
an answer rule speaks only when its tool ran and the answer misses every pattern; the deployment
file is validated and a bad one raises; a user's rules are their own, through the routes; and the
plugin turns a matching call into the host's ask or deny.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import jwt
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import api.server as server  # noqa: E402
from agent_runtime import identity, plugins, rules  # noqa: E402

SECRET = "s" * 64
COOKIE = "jwt-access-token-dev"
ALICE = "http://cilogon.org/serverE/users/137206"
BOB = "http://cilogon.org/serverE/users/999999"

TRACTS = {"id": "big-tract-fetch", "kind": "tool", "tool": "admin_boundary",
          "if": {"subdivide": {"eq": "tracts"}}, "then": "ask", "reason": "A large download. Go ahead?"}
NO_WEB = {"id": "no-outside-web", "kind": "tool", "tool": ["web_fetch"],
          "if": {"url": {"host_not_in": ["census.gov", "usgs.gov"]}}, "then": "deny",
          "reason": "Only Census and USGS pages may be fetched here."}
TILES = {"id": "tile-budget", "kind": "tool", "tool": "embed_zones",
         "if": {"max_tiles": {"missing": True}}, "then": "ask", "reason": "No tile budget was set."}
DATES = {"id": "name-the-dates", "kind": "answer", "when_tool": ["embed_region"],
         "must_mention_any": [r"20\d\d"], "message": "Say which dates the embedding covers."}


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_SECRET", SECRET)
    monkeypatch.setenv("JWT_ACCESS_TOKEN_NAME", COOKIE)
    for var in ("DEMO_MODE", "AGENT_CHAT_API_KEY", "AGENT_TOKEN_STRICT", "AGENT_TOKEN_VERIFY",
                "AGENT_MIN_ROLE", rules.FILE_ENV):
        monkeypatch.delenv(var, raising=False)
    rules._DEPLOYMENT.update(path=None, rules=[])


def client_as(user_id=None, role=4):
    client = server.app.test_client()
    if user_id:
        token = jwt.encode({"id": user_id, "role": role, "exp": int(time.time()) + 3600},
                           SECRET, algorithm="HS256")
        client.set_cookie(COOKIE, token, domain="localhost")
    return client


@pytest.mark.parametrize("rule,needle", [
    ({**TRACTS, "then": "allow"}, "never allows"),
    ({**TRACTS, "id": "Bad Id"}, "id must be"),
    ({**TRACTS, "kind": "prompt"}, "kind must be"),
    ({**TRACTS, "tool": []}, "must name one tool"),
    ({**TRACTS, "if": {"subdivide": {"like": "t"}}}, "unknown operator"),
    ({**TRACTS, "if": {"max_tiles": {"gt": "500"}}}, "compares with a number"),
    ({**TRACTS, "reason": ""}, "reason needs"),
    ({**DATES, "must_mention_any": []}, "1 to 10 patterns"),
    ({**DATES, "must_mention_any": ["("]}, "not a valid pattern"),
])
def test_validation_names_the_problem(rule, needle):
    with pytest.raises(rules.RuleError, match=needle):
        rules.validate_rule(rule)


def test_ids_may_not_repeat():
    with pytest.raises(rules.RuleError, match="ids repeat"):
        rules.validate_rules([TRACTS, TRACTS])


def test_conditions_and_the_most_restrictive_rule():
    rs = rules.validate_rules([TRACTS, NO_WEB, TILES])
    assert rules.tool_verdict("admin_boundary", {"area": "Champaign", "subdivide": "tracts"}, rs)["verdict"] == "ask"
    assert rules.tool_verdict("admin_boundary", {"area": "Champaign"}, rs) is None
    assert rules.tool_verdict("web_fetch", {"url": "https://www2.census.gov/x.csv"}, rs) is None
    denied = rules.tool_verdict("web_fetch", {"url": "https://example.com/"}, rs)
    assert denied == {"verdict": "deny", "reason": NO_WEB["reason"], "rule": "no-outside-web"}
    assert rules.tool_verdict("embed_zones", {"zones_file_id": "f"}, rs)["verdict"] == "ask"
    assert rules.tool_verdict("embed_zones", {"max_tiles": 50}, rs) is None
    both = rules.validate_rules([{**TRACTS, "id": "a"}, {**TRACTS, "id": "b", "then": "deny", "reason": "No."}])
    assert rules.tool_verdict("admin_boundary", {"subdivide": "tracts"}, both)["verdict"] == "deny"


def test_an_answer_rule_speaks_only_when_its_tool_ran_and_the_answer_misses():
    rs = rules.validate_rules([DATES])
    ran = {"answer": "Here is the GSE embedding.", "tool_calls": [{"name": "embed_region", "args": {}}]}
    assert "Say which dates" in rules.answer_observation(ran, rs)
    assert rules.answer_observation({**ran, "answer": "The 2022 summer composite."}, rs) is None
    assert rules.answer_observation({"answer": "No embedding.", "tool_calls": []}, rs) is None


def test_the_deployment_file_is_validated(tmp_path, monkeypatch):
    good = tmp_path / "rules.json"
    good.write_text(json.dumps({"rules": [TRACTS]}))
    monkeypatch.setenv(rules.FILE_ENV, str(good))
    assert [r["id"] for r in rules.deployment_rules()] == ["big-tract-fetch"]
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([{**TRACTS, "then": "allow"}]))
    monkeypatch.setenv(rules.FILE_ENV, str(bad))
    with pytest.raises(rules.RuleError, match="never allows"):
        rules.deployment_rules()
    monkeypatch.setenv(rules.FILE_ENV, str(tmp_path / "absent.json"))
    with pytest.raises(rules.RuleError):
        rules.deployment_rules()


def test_a_users_rules_are_their_own_through_the_routes():
    alice = client_as(ALICE)
    res = alice.put("/agent/rules", json={"rules": [TRACTS]})
    assert res.status_code == 200 and [r["id"] for r in res.get_json()["mine"]] == ["big-tract-fetch"]
    assert client_as(BOB).get("/agent/rules").get_json()["mine"] == []
    bad = alice.put("/agent/rules", json={"rules": [{**TRACTS, "then": "allow"}]})
    assert bad.status_code == 400 and "never allows" in bad.get_json()["error"]
    assert [r["id"] for r in alice.get("/agent/rules").get_json()["mine"]] == ["big-tract-fetch"], \
        "a refused save keeps the rules that were there"


def test_the_plugin_turns_a_matching_call_into_ask_or_deny(tmp_path, monkeypatch):
    f = tmp_path / "rules.json"
    f.write_text(json.dumps([NO_WEB]))
    monkeypatch.setenv(rules.FILE_ENV, str(f))
    reg = plugins.registry()
    ctx = plugins.TurnContext(peer="analyze", thread_id="t")
    assert reg.has_guards()
    d = reg.before_tool({"name": "web_fetch", "args": {"url": "https://example.com"}}, ctx)
    assert d.verdict == "deny" and d.reason == NO_WEB["reason"] and d.plugin == "rules"
    assert reg.before_tool({"name": "web_fetch", "args": {"url": "https://usgs.gov/a"}}, ctx).verdict == "allow"
    rules.save_user_rules(ALICE, [TRACTS])
    token = identity.set_user(identity.User(id=ALICE, role=4))
    try:
        assert reg.before_tool({"name": "admin_boundary", "args": {"subdivide": "tracts"}}, ctx).verdict == "ask"
    finally:
        identity.reset_user(token)
    assert reg.before_tool({"name": "admin_boundary", "args": {"subdivide": "tracts"}}, ctx).verdict == "allow", \
        "Alice's rule is hers alone"
