"""A code container with network runs under a declared runtime (plan step 5, architecture stage 299).

Under test: unset, every argv is the one it was and one warning says the runs are not under gVisor;
set, every container that joins the egress network (a run, a live kernel, an install and a user's
package build) carries ``--runtime``, and a container without network does not; a value that is not
a runtime name keeps the container offline rather than start it on a runtime nobody chose.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from agent_runtime import code_execution as ce, user_packages
from gateway.egress import policy

SECRET = "s3cret-for-tests"


@pytest.fixture
def egress(monkeypatch):
    for name in (policy.HOSTS_ENV, policy.ALLOW_ALL_ENV, policy.PROXY_ENV, policy.NETWORK_ENV,
                 ce.EXEC_NETWORK_ENV, ce.SERVICE_ENV, "AGENT_CODE_EXEC_EXTRA_CA",
                 "AGENT_CODE_EXEC_EGRESS_PROFILES", ce.EGRESS_RUNTIME_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(policy.LEVEL_ENV, "geodata")
    monkeypatch.setenv(policy.SECRET_ENV, SECRET)
    monkeypatch.setattr(ce, "_RUNTIME_WARNED", [])
    return monkeypatch


def argvs(tmp_path):
    ex = ce.DockerCodeExecutor(image="img:test")
    work = tmp_path / "w"
    work.mkdir(exist_ok=True)
    return {"run": ex.build_argv(work, "agentexec_r"),
            "kernel": ex.build_kernel_argv(work, "agentexec_k", ""),
            "install": ex.build_install_argv(work, ["x"], "agentexec_i"),
            "userpip": user_packages.build_argv(ex, work, tmp_path / "c", "agentexec_userpip_u")}


def runtime_of(argv):
    return argv[argv.index("--runtime") + 1] if "--runtime" in argv else None


def test_unset_changes_nothing_and_says_so_once(egress, tmp_path, caplog):
    caplog.set_level("WARNING", logger=ce._LOG.name)
    got = argvs(tmp_path)
    assert all(runtime_of(a) is None for a in got.values())
    assert all("--network" in a and policy.DEFAULT_NETWORK in a for a in got.values())
    said = [r for r in caplog.records if ce.EGRESS_RUNTIME_ENV in r.getMessage()]
    assert len(said) == 1 and "not gVisor" in said[0].getMessage()


def test_every_networked_container_gets_the_runtime(egress, tmp_path):
    egress.setenv(ce.EGRESS_RUNTIME_ENV, "runsc")
    got = argvs(tmp_path)
    assert {k: runtime_of(a) for k, a in got.items()} == dict.fromkeys(got, "runsc")
    for argv in got.values():
        assert argv.index("--runtime") < argv.index("img:test"), "a docker flag, not the program's"


def test_a_container_without_network_is_unchanged(egress, tmp_path):
    egress.setenv(ce.EGRESS_RUNTIME_ENV, "runsc")
    egress.setenv(policy.LEVEL_ENV, "off")
    run = ce.DockerCodeExecutor(image="img:test").build_argv(tmp_path, "agentexec_r")
    assert runtime_of(run) is None and run[run.index("--network") + 1] == "none"


@pytest.mark.parametrize("bad", ["runsc --privileged", "-v", "../runsc", "runsc;id", "a" * 65])
def test_a_name_that_is_not_a_runtime_keeps_the_container_offline(egress, tmp_path, bad):
    egress.setenv(ce.EGRESS_RUNTIME_ENV, bad)
    assert ce.egress_args("agentexec_x", "t") == []
    run = ce.DockerCodeExecutor(image="img:test").build_argv(tmp_path, "agentexec_r")
    assert run[run.index("--network") + 1] == "none" and runtime_of(run) is None
