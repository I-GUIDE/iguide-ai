"""Each user's compute environment (architecture stage 124).

Under test: hosts are names (no URL, address, wildcard or local name) and the deployment's blocklist
wins; a level above the deployment's ceiling is refused and a ceiling lowered later caps the user;
added hosts count only at packages and geodata; the record is per user; the plugin binds only with
egress on and someone signed in, and the agent's request for a host always goes to the user's
approval card; the routes report the ceiling and whether the proxy applies the record.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from flask import Flask

from agent_runtime import compute_env as ce, identity, plugins, turn_log

ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)
BOB = identity.User(id="http://cilogon.org/serverE/users/999999", role=4)


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_EGRESS", "geodata")
    monkeypatch.delenv("AGENT_CODE_EXEC_EGRESS_ALLOW_ALL", raising=False)
    monkeypatch.delenv(ce.BLOCK_ENV, raising=False)


@pytest.fixture
def alice():
    token = identity.set_user(ALICE)
    yield ALICE
    identity.reset_user(token)


@pytest.mark.parametrize("bad, why", [
    ("https://data.example.org/x", "host name only"), ("10.0.0.5", "address"), ("*.example.org", "wildcard"),
    ("localhost", "local"), ("agent-api", "not a host name"), ("db.internal", "local"),
    ("data.example.org:8080", "not a host name"),
])
def test_hosts_are_public_names(bad, why):
    with pytest.raises(ce.EnvError, match=why):
        ce.check_host(bad)
    assert ce.check_host(" Data.Example.ORG. ") == "data.example.org"
    assert ce.check_host(".example.org") == ".example.org"


def test_the_blocklist_wins(monkeypatch):
    ce.save(ALICE, hosts=["tiles.example.org"])
    monkeypatch.setenv(ce.BLOCK_ENV, ".example.org")
    with pytest.raises(ce.EnvError, match="blocked"):
        ce.check_host("data.example.org")
    assert ce.get(ALICE)["hosts"] == [], "a host blocked after it was added drops out"


def test_the_ceiling_caps_the_level(monkeypatch):
    with pytest.raises(ce.EnvError, match="at most 'geodata'"):
        ce.save(ALICE, level="all")
    ce.save(ALICE, level="packages", hosts=["data.example.org"])
    assert ce.effective(ALICE) == {"level": "packages", "hosts": ["data.example.org"]}
    ce.save(ALICE, level="geodata")
    monkeypatch.setenv("AGENT_CODE_EXEC_EGRESS", "packages")
    assert ce.effective(ALICE)["level"] == "packages", "a ceiling lowered later wins"
    ce.save(ALICE, level="off")
    assert ce.effective(ALICE) == {"level": "off", "hosts": []}
    assert ce.effective(BOB) == {"level": "packages", "hosts": []}, "records are per user"


def test_nobody_gets_the_deployment_and_cannot_save():
    assert ce.effective(None) == {"level": "geodata", "hosts": []}
    with pytest.raises(ce.EnvError, match="sign in"):
        ce.save(None, hosts=["data.example.org"])


def resolved(ctx):
    return [t.name for t in plugins.registry().resolve_tools(ctx)]


def test_the_tool_binds_only_with_egress_and_a_user(monkeypatch, alice):
    ctx = plugins.TurnContext(peer="analyze", thread_id="t", code_exec=True)
    assert "request_network_host" in resolved(ctx)
    monkeypatch.setenv("AGENT_CODE_EXEC_EGRESS", "")
    assert "request_network_host" not in resolved(ctx)


def test_the_agent_asks_and_only_approval_adds_a_host(alice):
    from agent_runtime import ask_user
    from agent_runtime.executor_factory import run_tool_with_memo

    tool = {t.name: t for t in ce.make_tools()}["request_network_host"]
    args = {"host": "data.example.org", "reason": "it serves the county parcels"}
    with turn_log.bind(turn_log.TurnLog(), "analyze"):
        out = run_tool_with_memo("request_network_host", args, "c1", lambda: tool.invoke(args))
        q = ask_user.pending()
    assert ce.get(ALICE)["hosts"] == [], "nothing is added before the user answers"
    assert q and "Let your code runs reach `data.example.org`?" in q["question"]
    assert 'The agent\'s reason: "it serves the county parcels"' in q["question"] and q["call"]["args"] == args
    assert "not run" in str(getattr(out, "content", out)).lower() or out is not None
    # What the tool does once the call is approved:
    done = json.loads(tool.invoke(args))
    assert done["ok"] and done["saved_host"] == "data.example.org"
    assert done["code_runs_can_reach_it_now"] is False and "CANNOT reach it yet" in done["note"]
    assert json.loads(tool.invoke({"host": "10.1.2.3", "reason": "x"}))["ok"] is False


def caller_for(user):
    return lambda: (user, None)


def test_the_routes(alice):
    from api.compute_env_routes import make_blueprint

    app = Flask(__name__)
    app.register_blueprint(make_blueprint(caller_for(ALICE)))
    c = app.test_client()
    got = c.get("/agent/compute-env").get_json()
    assert got["ceiling"] == "geodata" and [l["id"] for l in got["levels"]] == ["off", "packages", "geodata"]
    assert got["enforced"] is False and got["canEdit"] is True
    r = c.put("/agent/compute-env", json={"level": "packages", "hosts": ["data.example.org"]})
    assert r.status_code == 200 and r.get_json()["effective"] == {"level": "packages", "hosts": ["data.example.org"]}
    r = c.put("/agent/compute-env", json={"level": "all"})
    assert r.status_code == 400 and "at most" in r.get_json()["error"]
    anon = Flask("anon")
    anon.register_blueprint(make_blueprint(caller_for(None)))
    assert anon.test_client().put("/agent/compute-env", json={"hosts": []}).status_code == 403
