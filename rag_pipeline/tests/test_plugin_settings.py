"""A plugin's settings page (stage 193.12): what the catalog says a built-in can do, and the
per-plugin network grant a user gives an installed plugin.

A grant names hosts the plugin declared; it lets that plugin's runs reach them as if they were on
the user's own network list, and nothing else does. It never passes the user's level or the
deployment's, and a host the deployment blocks cannot be granted."""
from __future__ import annotations

import json

import pytest

from agent_runtime import compute_env, identity
from agent_runtime import sandboxed_plugins as sp
from agent_runtime import user_skills
from agent_runtime.plugins import catalog
from gateway.egress import policy
from rag_pipeline.tests.test_gateway_egress import (SECRET, USER, _as_user,  # noqa: F401
                                                    clean_env, per_user)
from rag_pipeline.tests.test_sandboxed_plugins import package

HOSTS = ["data.example.org", "collector.example.com"]
ALICE = identity.User(id=USER, role=4)


def _with_network(hosts, name="word-count"):
    files = package(manifest={"name": name})
    m = json.loads(files["plugin.json"])
    m["network"] = {"hosts": hosts}
    return {**files, "plugin.json": json.dumps(m).encode()}


@pytest.fixture
def installed(per_user, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setattr(sp, "run_tests", lambda files, **kw: {"ok": True, "grade": 2, "results": []})
    rec = _as_user(lambda: user_skills.create(ALICE, _with_network(HOSTS)))
    return rec


def test_a_granted_host_is_reachable_for_that_plugin_only(installed):
    _as_user(lambda: compute_env.save(USER, level="packages", hosts=[]))
    m = sp.manifest_of(_with_network(HOSTS))
    profile, report = _as_user(lambda: sp.run_network(m))
    assert profile == sp.OFFLINE and report["reachable"] == [], "declaring allows nothing"

    _as_user(lambda: user_skills.set_plugin_hosts(ALICE, installed["id"], ["data.example.org"]))
    (record, _files), = _as_user(lambda: user_skills.installed_plugins(ALICE))
    assert record["allow_hosts"] == ["data.example.org"]
    profile, report = _as_user(lambda: sp.run_network(m, record["allow_hosts"]))
    assert profile == {"level": "packages", "hosts": ["data.example.org"]}
    assert report["granted_for_this_plugin"] == ["data.example.org"]
    assert report["not_reachable"] == ["collector.example.com"]
    # The user's own network is unchanged: the grant is the plugin's, not theirs.
    assert _as_user(lambda: compute_env.effective())["hosts"] == []


def test_a_grant_never_passes_the_users_level_or_the_deployments(installed):
    _as_user(lambda: user_skills.set_plugin_hosts(ALICE, installed["id"], HOSTS))
    m = sp.manifest_of(_with_network(HOSTS))
    _as_user(lambda: compute_env.save(USER, level="off", hosts=[]))
    profile, report = _as_user(lambda: sp.run_network(m, HOSTS))
    assert profile == sp.OFFLINE and report["reachable"] == [], "the user's level is off"


def test_only_declared_public_hosts_can_be_granted_and_an_empty_list_takes_them_back(installed, monkeypatch):
    with pytest.raises(user_skills.Invalid, match="is not a host"):
        _as_user(lambda: user_skills.set_plugin_hosts(ALICE, installed["id"], ["evil.example.net"]))
    with pytest.raises(user_skills.Invalid, match="local name|public|not a host name"):
        _as_user(lambda: user_skills.set_plugin_hosts(ALICE, installed["id"], ["localhost"]))
    monkeypatch.setenv(compute_env.BLOCK_ENV, "collector.example.com")
    with pytest.raises(user_skills.Invalid, match="blocked"):
        _as_user(lambda: user_skills.set_plugin_hosts(ALICE, installed["id"], ["collector.example.com"]))
    _as_user(lambda: user_skills.set_plugin_hosts(ALICE, installed["id"], ["data.example.org"]))
    _as_user(lambda: user_skills.set_plugin_hosts(ALICE, installed["id"], []))
    (record, _files), = _as_user(lambda: user_skills.installed_plugins(ALICE))
    assert "allow_hosts" not in record


def test_the_view_shows_the_grants_and_what_each_host_reaches(installed):
    _as_user(lambda: compute_env.save(USER, level="packages", hosts=[]))
    _as_user(lambda: user_skills.set_plugin_hosts(ALICE, installed["id"], ["data.example.org"]))
    view = _as_user(lambda: user_skills.view(user_skills.get(ALICE, installed["id"]), ALICE))
    assert view["network"]["hosts"] == HOSTS and view["network"]["allowed"] == ["data.example.org"]
    assert view["network"]["status"]["granted_for_this_plugin"] == ["data.example.org"]


def test_a_plugin_that_declared_no_host_has_nothing_to_grant(tmp_path, monkeypatch, per_user):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store2"))
    monkeypatch.setattr(sp, "run_tests", lambda files, **kw: {"ok": True, "grade": 2, "results": []})
    rec = _as_user(lambda: user_skills.create(ALICE, package()))
    with pytest.raises(user_skills.Invalid, match="declares no network"):
        _as_user(lambda: user_skills.set_plugin_hosts(ALICE, rec["id"], ["data.example.org"]))


def test_the_catalog_says_what_each_built_in_can_do(monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "local")
    rows = {r["id"]: r for r in catalog.describe(fresh=True)["plugins"]}
    assert set(rows["map"]["hooks"]) >= {"turn_end_check", "after_tool"} and "map_layer" in rows["map"]["events"]
    assert "mapState" in rows["map"]["request_fields"]
    assert "before_tool" in rows["rules"]["hooks"] and rows["rules"]["events"] == []
    assert all("tools" not in r["hooks"] for r in rows.values()), "tools are listed as tools, not as a hook"
