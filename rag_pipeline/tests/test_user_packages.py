"""Each user's own packages and setup script, built into a cache their runs mount (stage 295).

Under test: the packages follow a run's dependency rules and the script is bounded text; the
cache key moves with every input; the status walks none, due, ready, stale and failed; a build
writes its marker only on success, refuses a cache over the size cap, and removes older builds;
a run's argv without a cache is the one it was, and with one mounts it read-only after
everything else on PYTHONPATH; a run drops the packages the cache already holds; the service
and local backends have no cache, and nor has a deployment whose code has no network; the routes
start a build; the prompt names ready packages.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask

from agent_runtime import code_execution as ce, compute_env, identity, user_packages as up

ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv(ce.WORK_ROOT_ENV, str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_CODE_EXEC_EGRESS", "packages")
    monkeypatch.setenv("AGENT_CODE_EXEC_EGRESS_SECRET", "s3cret-for-tests")
    for name in ("AGENT_CODE_EXEC_SERVICE_URL", "AGENT_CODE_EXEC_NETWORK", "AGENT_CODE_EXEC_EGRESS_PROFILES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(up, "_LOCKS", {})


@pytest.fixture
def docker(monkeypatch):
    ex = ce.DockerCodeExecutor(image="img:test")
    monkeypatch.setattr(ex, "preinstalled_versions", lambda: {"numpy": "2.4.6"})
    monkeypatch.setattr(ex, "preinstalled", lambda: frozenset({"numpy"}))
    return ex


class FakeBuild:
    """``fork_safe.run`` for the build: writes what pip would into the mounted cache."""

    def __init__(self, rc=0, out="installed", files=("rasterstats",), size=0):
        self.rc, self.out, self.files, self.size, self.argvs = rc, out, files, size, []

    def __call__(self, argv, **kw):
        self.argvs.append(argv)
        if argv[:2] == ["docker", "kill"]:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        cache = Path(next(a.split(":")[0] for a in argv if a.endswith(f":{up.MOUNT}:rw")))
        for name in self.files:
            (cache / name).mkdir()
            (cache / name / "__init__.py").write_text("")
            meta = cache / f"{name}-1.0.dist-info"
            meta.mkdir()
            (meta / "RECORD").write_text("")
        if self.size:
            (cache / "blob.bin").write_bytes(b"\0" * self.size)
        return SimpleNamespace(returncode=self.rc, stdout=self.out, stderr="")


# --- the record --------------------------------------------------------------

def test_packages_follow_a_runs_dependency_rules():
    assert up.check_packages("rasterstats, xarray>=2024.1 rasterstats") == ["rasterstats",
                                                                            "xarray>=2024.1"]
    assert up.check_packages(None) == []
    for bad in (["--index-url", "https://evil.example/simple"], ["git+https://x.example/r.git"]):
        with pytest.raises(up.PackagesError, match="not installable"):
            up.check_packages(bad)
    with pytest.raises(up.PackagesError, match="at most"):
        up.check_packages([f"pkg{i}" for i in range(up.MAX_PACKAGES + 1)])
    with pytest.raises(up.PackagesError, match="list"):
        up.check_packages({"a": 1})


def test_the_script_is_bounded_text():
    assert up.check_script("echo hi\r\napt list\r\n\n") == "echo hi\napt list\n"
    assert up.check_script("   ") == ""
    with pytest.raises(up.PackagesError, match="at most"):
        up.check_script("x" * (up.MAX_SCRIPT_CHARS + 1))
    with pytest.raises(up.PackagesError, match="text"):
        up.check_script("a\x00b")


def test_save_validates_and_keeps_both():
    compute_env.save(ALICE, packages="rasterstats", setup="echo ok")
    assert compute_env.get(ALICE)["packages"] == ["rasterstats"]
    assert compute_env.get(ALICE)["setup"] == "echo ok\n"
    with pytest.raises(compute_env.EnvError, match="not installable"):
        compute_env.save(ALICE, packages=["--pre"])
    assert compute_env.get(ALICE)["packages"] == ["rasterstats"], "a refused save changes nothing"


def test_the_cache_key_moves_with_every_input():
    spec = {"packages": ["a"], "setup": ""}
    base = up.cache_key(spec, "img:1", "numpy==2\n")
    assert up.cache_key(dict(spec), "img:1", "numpy==2\n") == base
    assert up.cache_key({"packages": ["b"], "setup": ""}, "img:1", "numpy==2\n") != base
    assert up.cache_key({"packages": ["a"], "setup": "x"}, "img:1", "numpy==2\n") != base
    assert up.cache_key(spec, "img:2", "numpy==2\n") != base
    assert up.cache_key(spec, "img:1", "numpy==3\n") != base


# --- the build ---------------------------------------------------------------

def test_status_walks_from_none_to_ready_to_stale(docker, monkeypatch):
    fake = FakeBuild()
    monkeypatch.setattr(ce.fork_safe, "run", fake)
    assert up.status(docker, ALICE) == {"state": "none"}
    assert up.status(docker, None) == {"state": "none"}
    compute_env.save(ALICE, packages=["rasterstats"])
    assert up.status(docker, ALICE)["state"] == "due"
    assert up.ready(docker, ALICE) is None
    st = up.build(docker, ALICE)
    assert st["state"] == "ready" and "installed" in st["log"]
    path = up.ready(docker, ALICE)
    assert path is not None and (path / up.MARKER).is_file()
    assert up.installed_names(path) == frozenset({"rasterstats"})
    assert up.build(docker, ALICE)["state"] == "ready" and len(fake.argvs) == 1, \
        "a ready cache is not built again"
    compute_env.save(ALICE, setup="echo more")
    assert up.status(docker, ALICE)["state"] == "stale"
    assert up.ready(docker, ALICE) is None, "a run never mounts a cache built from other inputs"


def test_a_new_build_removes_the_old_one(docker, monkeypatch):
    monkeypatch.setattr(ce.fork_safe, "run", FakeBuild())
    compute_env.save(ALICE, packages=["rasterstats"])
    first = up.build(docker, ALICE) and up.ready(docker, ALICE)
    compute_env.save(ALICE, packages=["rasterstats", "xarray"])
    up.build(docker, ALICE)
    second = up.ready(docker, ALICE)
    assert second is not None and second != first
    assert not first.exists()
    assert [p.name for p in second.parent.iterdir()] == [second.name]


def test_a_failed_build_keeps_its_log_and_marks_nothing_ready(docker, monkeypatch):
    monkeypatch.setattr(ce.fork_safe, "run", FakeBuild(rc=1, out="ERROR: no matching dist"))
    compute_env.save(ALICE, packages=["rasterstats"])
    st = up.build(docker, ALICE)
    assert st["state"] == "failed" and "no matching dist" in st["log"]
    assert up.ready(docker, ALICE) is None
    base = up._user_dir(ALICE.id)
    assert [p.name for p in base.iterdir()] == [up.FAILURE], "the half-built cache is gone"
    up.build_in_background(docker, ALICE)                 # failed: not started again on its own
    assert up.status(docker, ALICE)["state"] == "failed"
    up.forget_failure(ALICE)
    assert up.status(docker, ALICE)["state"] == "due"


def test_a_build_over_the_size_cap_is_refused(docker, monkeypatch):
    monkeypatch.setattr(ce, "DEPS_CACHE_MAX_MB", 1)
    monkeypatch.setattr(ce.fork_safe, "run", FakeBuild(size=2 * 1024 * 1024))
    compute_env.save(ALICE, packages=["rasterstats"])
    st = up.build(docker, ALICE)
    assert st["state"] == "failed" and "over this deployment's 1 MB cap" in st["log"]
    assert up.ready(docker, ALICE) is None


def test_a_build_that_cannot_start_is_a_failure(docker, monkeypatch):
    def boom(argv, **kw):
        if argv[:2] == ["docker", "kill"]:
            return SimpleNamespace(returncode=0)
        raise FileNotFoundError("docker")

    monkeypatch.setattr(ce.fork_safe, "run", boom)
    compute_env.save(ALICE, packages=["rasterstats"])
    st = up.build(docker, ALICE)
    assert st["state"] == "failed" and "FileNotFoundError" in st["log"]


def test_the_build_runs_in_the_install_posture(docker, tmp_path):
    work, cache = tmp_path / "w", tmp_path / "c"
    work.mkdir()
    (work / "constraints.txt").write_text("numpy==2.4.6\n")
    argv = up.build_argv(docker, work, cache, "agentexec_userpip_x")
    s = " ".join(argv)
    assert f"{cache}:{up.MOUNT}:rw" in s and f"{work}:/work:rw" in s
    assert "--cap-drop ALL" in s and "no-new-privileges" in s
    assert f"--memory {docker.install_memory}" in s
    assert "CONSTRAINTS=/work/constraints.txt" in s
    assert argv[-3:] == ["img:test", "bash", "/work/wrapper.sh"]
    # Nothing of the agent's own is mounted: only the build's work dir and the user's cache.
    assert [argv[i + 1] for i, a in enumerate(argv) if a == "-v"] == [
        f"{work}:/work:rw", f"{cache}:{up.MOUNT}:rw"]


def test_the_wrapper_pins_to_the_image_and_runs_the_script_strictly():
    assert "--constraint" in up.WRAPPER and "--target \"$USER_DEPS\"" in up.WRAPPER
    assert "bash -eu /work/setup.sh" in up.WRAPPER


# --- the run -----------------------------------------------------------------

def test_a_run_without_a_cache_is_the_run_it_was(docker):
    argv = docker.build_argv(Path("/w"), "n")
    assert up.MOUNT not in " ".join(argv)
    assert argv[argv.index("--env", argv.index("--workdir")) + 1:].count("PYTHONPATH=/work/.deps") == 1
    kernel = docker.build_kernel_argv(Path("/w"), "n", "")
    assert up.MOUNT not in " ".join(kernel)


def test_a_run_with_a_cache_mounts_it_read_only_and_last(docker, tmp_path):
    for argv in (docker.build_argv(Path("/w"), "n", user_deps=tmp_path),
                 docker.build_kernel_argv(Path("/w"), "n", "", user_deps=tmp_path)):
        s = " ".join(argv)
        assert f"{tmp_path}:{up.MOUNT}:ro" in s
        assert f":{up.MOUNT}:rw" not in s
        pythonpath = next(a for a in argv if a.startswith("PYTHONPATH="))
        assert pythonpath.endswith(f":{up.MOUNT}"), "the conversation's .deps wins over it"
        assert f"PATH={up.MOUNT}/bin:" in s
        assert "--read-only" in s


def test_a_run_mounts_the_ready_cache_and_does_not_reinstall_it(docker, monkeypatch, tmp_path):
    monkeypatch.setattr(ce.fork_safe, "run", FakeBuild())
    compute_env.save(ALICE, packages=["rasterstats"])
    up.build(docker, ALICE)
    monkeypatch.setattr(identity, "personal_user", lambda: ALICE)
    seen = {}

    def phases(self, work, timeout, deps, deps_cache, entrypoint, bridge_dir, info, turn):
        seen["deps"], seen["user_deps"] = list(deps or []), info.user_deps
        return 0, "ok", "", False, None

    monkeypatch.setattr(ce.DockerCodeExecutor, "_run_phases", phases)
    docker.execute("import rasterstats, xarray\nprint(1)", dependencies=["rasterstats", "xarray"])
    assert seen["user_deps"] == up.ready(docker, ALICE)
    assert "rasterstats" not in seen["deps"] and "xarray" in seen["deps"]


def test_a_run_with_nothing_built_starts_a_build_and_does_not_wait(docker, monkeypatch):
    compute_env.save(ALICE, packages=["rasterstats"])
    monkeypatch.setattr(identity, "personal_user", lambda: ALICE)
    started = []
    monkeypatch.setattr(up, "build_in_background", lambda ex, user: started.append(user))
    assert up.for_run(docker) is None
    assert started == [ALICE]


def _has_no_cache(ex, why):
    assert up.supported(ex) is False and why in up.unsupported(ex)
    assert up.ready(ex, ALICE) is None
    for got in (up.status(ex, ALICE), up.build(ex, ALICE)):
        assert got["state"] == "unsupported" and why in got["reason"]


def test_the_other_backends_have_no_cache(monkeypatch):
    compute_env.save(ALICE, packages=["rasterstats"])
    service = ce.ServiceCodeExecutor.__new__(ce.ServiceCodeExecutor)
    for ex in (ce.LocalSubprocessExecutor(), service, None):
        _has_no_cache(ex, "does not mount")


def test_where_code_has_no_network_there_is_no_cache(docker, monkeypatch):
    """The script and a package's own build run code with a network (stage 368). What was built while
    code had one is not used either."""
    fake = FakeBuild()
    monkeypatch.setattr(ce.fork_safe, "run", fake)
    monkeypatch.setattr(identity, "personal_user", lambda: ALICE)
    compute_env.save(ALICE, packages=["rasterstats"], setup="echo hi")
    up.build(docker, ALICE)
    assert up.for_run(docker) is not None and len(fake.argvs) == 1
    monkeypatch.setenv("AGENT_CODE_EXEC_EGRESS", "off")
    _has_no_cache(docker, "gives code no network")
    with monkeypatch.context() as mp:
        mp.setattr(up.threading, "Thread", lambda *a, **kw: pytest.fail("a build was started"))
        assert up.for_run(docker) is None and len(fake.argvs) == 1
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv("AGENT_CODE_EXEC_NETWORK", "1")
    assert up.unsupported(docker) is None, "a developer's own machine, where runs have its network"


# --- the panel and the prompt --------------------------------------------------

def _app():
    from api.compute_env_routes import make_blueprint

    app = Flask(__name__)
    app.register_blueprint(make_blueprint(lambda: (ALICE, None)))
    return app.test_client()


def test_saving_packages_starts_a_build(docker, monkeypatch):
    monkeypatch.setattr(up, "executor", lambda: docker)
    calls = []
    monkeypatch.setattr(up, "build_in_background", lambda ex, user: calls.append(user))
    client = _app()
    r = client.put("/agent/compute-env", json={"packages": ["rasterstats"], "setup": "echo hi"})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["packages"] == ["rasterstats"] and body["setup"] == "echo hi\n"
    assert body["build"]["state"] == "due" and calls == [ALICE]
    assert client.put("/agent/compute-env", json={"level": "keep"}).status_code == 200
    assert calls == [ALICE], "a save that does not touch them starts nothing"
    r = client.put("/agent/compute-env", json={"packages": ["--pre"]})
    assert r.status_code == 400 and "not installable" in r.get_json()["error"]


def test_rebuild_forgets_the_failure(docker, monkeypatch):
    monkeypatch.setattr(ce.fork_safe, "run", FakeBuild(rc=1, out="boom"))
    monkeypatch.setattr(up, "executor", lambda: docker)
    compute_env.save(ALICE, packages=["rasterstats"])
    up.build(docker, ALICE)
    calls = []
    monkeypatch.setattr(up, "build_in_background", lambda ex, user: calls.append(user))
    body = _app().post("/agent/compute-env/build").get_json()
    assert body["build"]["state"] == "due" and calls == [ALICE]


def test_the_prompt_names_the_packages_only_once_ready(docker, monkeypatch):
    monkeypatch.setattr(ce.fork_safe, "run", FakeBuild())
    monkeypatch.setattr(up, "executor", lambda: docker)
    monkeypatch.setattr(identity, "personal_user", lambda: ALICE)
    compute_env.save(ALICE, packages=["rasterstats"])
    assert "rasterstats" not in (compute_env.keys_note() or "")
    up.build(docker, ALICE)
    assert "rasterstats" in compute_env.keys_note()
