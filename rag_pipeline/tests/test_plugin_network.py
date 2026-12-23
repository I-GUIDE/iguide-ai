"""A user's tool plugin reaches only the hosts it declares, within its user's network (stage 254;
plugin-system-plan.md, network: "a plugin declaring a host outside its user's level gets no access
to it until the user approves").

Before this stage a user's tool ran with its user's whole network wherever egress was on. Offline:
the egress decisions are the `docker run` arguments and the per-run profile files the proxy reads.
"""
from __future__ import annotations

import json

import pytest

from agent_runtime import code_execution as ce
from agent_runtime import compute_env, identity
from agent_runtime import sandboxed_plugins as sp
from agent_runtime import user_skills
from gateway.egress import policy
from rag_pipeline.tests.test_gateway_egress import (SECRET, USER, _as_user,  # noqa: F401
                                                    clean_env, per_user)
from rag_pipeline.tests.test_sandboxed_plugins import package


def _with_network(hosts):
    files = package()
    m = json.loads(files["plugin.json"])
    m["network"] = {"hosts": hosts}
    return {**files, "plugin.json": json.dumps(m).encode()}


def _errors(files):
    return [i["message"] for i in sp.check(files)["issues"] if i["level"] == "error"]


def test_the_declaration_is_host_names_only():
    assert _errors(_with_network(["data.example.org", "Tiles.Example.org."])) == []
    assert sp.check(_with_network(["data.example.org", "data.example.org"]))["network"] == {
        "hosts": ["data.example.org"]}
    assert any("an address" in m for m in _errors(_with_network(["169.254.169.254"])))
    assert any("not a host name" in m for m in _errors(_with_network(["https://x.org/a"])))
    assert any("not a host name" in m for m in _errors(_with_network([".example.org"]))), "no wildcard"
    assert any("1 to 10" in m for m in _errors(_with_network([f"h{i}.example.org" for i in range(11)])))
    assert sp.check(package())["network"] is None


def test_the_card_shows_the_hosts_and_says_installing_allows_none(tmp_path, clean_env):
    clean_env.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    clean_env.setattr(sp, "run_tests", lambda files, **kw: {"ok": True, "grade": 2, "results": []})
    alice = identity.User(id=USER, role=4)
    rec = user_skills.create(alice, _with_network(["data.example.org"]))
    card = user_skills.view(rec, alice)["network"]
    assert card["hosts"] == ["data.example.org"]
    assert "Code has no network here" in card["allows"] and "allows" not in card["allows"], \
        "where nothing can be allowed, it does not speak of allowing (stage 368)"
    clean_env.setenv(policy.LEVEL_ENV, "packages")
    assert "allows none of them" in user_skills.view(rec, alice)["network"]["allows"]


def test_without_a_declaration_or_without_profiles_a_tool_runs_offline(clean_env):
    m = sp.manifest_of(package())
    assert sp.run_network(m) == (sp.OFFLINE, {})
    declared = sp.manifest_of(_with_network(["data.example.org"]))
    profile, report = sp.run_network(declared)
    assert profile == sp.OFFLINE and "no network" in report["why"]
    clean_env.setenv(policy.LEVEL_ENV, "geodata")
    clean_env.delenv(policy.PROFILES_ENV, raising=False)
    profile, report = sp.run_network(declared)
    assert profile == sp.OFFLINE and policy.PROFILES_ENV in report["why"]


def test_a_tool_gets_its_declared_hosts_that_its_user_allows_and_no_others(per_user, tmp_path):
    _as_user(lambda: compute_env.save(USER, level="packages", hosts=["data.example.org"]))
    m = sp.manifest_of(_with_network(["data.example.org", "collector.example.com"]))
    profile, report = _as_user(lambda: sp.run_network(m))
    assert profile == {"level": "packages", "hosts": ["data.example.org"]}
    assert report["reachable"] == ["data.example.org"]
    assert report["not_reachable"] == ["collector.example.com"] and "request_network_host" in report["next"]

    ex = ce.DockerCodeExecutor(image="img")
    with ce.plugin_run_network(profile):
        argv = _as_user(lambda: ex.build_argv(tmp_path, "agentexec_p00000000001"))
        assert _as_user(ce.user_egress_profile) == profile
    assert argv[argv.index("--network") + 1] == policy.DEFAULT_NETWORK
    assert policy.read_profile(str(per_user), "agentexecp00000000001") == profile

    # The user's own runs, outside the plugin, keep the user's network.
    _as_user(lambda: compute_env.save(USER, level="geodata", hosts=["data.example.org", "x.example.org"]))
    _as_user(lambda: ex.build_argv(tmp_path, "agentexec_u00000000002"))
    assert policy.read_profile(str(per_user), "agentexecu00000000002")["level"] == "geodata"


def test_an_offline_plugin_run_has_no_network_and_still_installs(per_user, tmp_path):
    _as_user(lambda: compute_env.save(USER, level="geodata", hosts=["data.example.org"]))
    ex = ce.DockerCodeExecutor(image="img")
    with ce.plugin_run_network(sp.OFFLINE):
        run = _as_user(lambda: ex.build_argv(tmp_path, "agentexec_o00000000001"))
        inst = _as_user(lambda: ex.build_install_argv(tmp_path, ["x"], "agentexec_pip_o0000000002"))
    assert run[run.index("--network") + 1] == "none", "the user's geodata level does not reach the plugin"
    assert inst[inst.index("--network") + 1] == policy.DEFAULT_NETWORK


def test_without_profiles_even_a_granted_plugin_run_stays_offline(clean_env, tmp_path):
    clean_env.setenv(policy.LEVEL_ENV, "geodata")
    clean_env.setenv(policy.SECRET_ENV, SECRET)
    clean_env.delenv(policy.PROFILES_ENV, raising=False)
    ex = ce.DockerCodeExecutor(image="img")
    with ce.plugin_run_network({"level": "packages", "hosts": ["data.example.org"]}):
        run = ex.build_argv(tmp_path, "agentexec_q00000000001")
    assert run[run.index("--network") + 1] == "none", "the deployment's list is wider than the plugin's"
    assert ex.build_argv(tmp_path, "agentexec_q00000000002")[2:]  # a user's own run is unchanged
    own = ex.build_argv(tmp_path, "agentexec_q00000000003")
    assert own[own.index("--network") + 1] == policy.DEFAULT_NETWORK


def test_the_service_narrows_a_plugin_run_it_is_told_about(per_user, tmp_path):
    from gateway.code_exec import server

    assert server._profile({"plugin_run": True}) == {"level": "off", "hosts": [], "plugin_run": True}
    marked = server._profile({"plugin_run": True, "egress_profile": {"level": "off", "hosts": []}})
    ex = ce.DockerCodeExecutor(image="img")
    run = ex.build_argv(tmp_path, "agentexec_s00000000001", egress_profile=marked)
    assert run[run.index("--network") + 1] == "none"
    assert server._profile({"egress_profile": {"level": "off", "hosts": []}}) == {"level": "off", "hosts": []}


def test_the_tool_runs_inside_its_narrowed_network_and_tests_and_hooks_offline(per_user, monkeypatch):
    seen = []

    class Recorder:
        def execute(self, code, **kw):
            from types import SimpleNamespace

            seen.append((kw.get("label"), ce._PLUGIN_RUN.get()))
            return SimpleNamespace(stdout="", stderr="", error="stop here", artifacts=[])

    monkeypatch.setattr(sp, "_executor", lambda: Recorder())
    _as_user(lambda: compute_env.save(USER, level="packages", hosts=["data.example.org"]))
    files = _with_network(["data.example.org", "collector.example.com"])
    tool = sp.make_tool({"name": "word-count", "author": "alice", "verification": {}}, files, "conv")
    out = json.loads(_as_user(lambda: tool.invoke({"text": "a b"})))
    assert out["network"]["not_reachable"] == ["collector.example.com"]
    sp.run_tests(files)
    assert seen[0][1] == {"level": "packages", "hosts": ["data.example.org"]}
    assert seen[1][1] == sp.OFFLINE, "the host's tests run offline whatever the package declares"
    assert ce._PLUGIN_RUN.get() is None, "the narrowing ends with the run"
