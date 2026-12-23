"""Gateway G2: the egress proxy's rules and the code execution service (Stage G2).

Offline. What Squid itself does was shown live (docs/agent-architecture-changes.md, Stage G2);
here the rules it is given, the explanations a run gets, the flags-off identity of the executor's
`docker run`, and the service's refusals and its client, with Docker replaced by a local process.
"""
from __future__ import annotations

import ipaddress
import os
import random
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agent_runtime import code_execution as ce
from agent_runtime import public_data_tools
from gateway.egress import log as egress_log
from gateway.egress import policy

SECRET = "s3cret-for-tests"


@pytest.fixture
def clean_env(monkeypatch):
    for name in (policy.LEVEL_ENV, policy.HOSTS_ENV, policy.ALLOW_ALL_ENV, policy.SECRET_ENV,
                 policy.PROXY_ENV, policy.NETWORK_ENV, ce.EXEC_NETWORK_ENV, ce.SERVICE_ENV,
                 ce.SERVICE_TOKEN_ENV, "AGENT_CODE_EXEC_EXTRA_CA", "AGENT_CODE_BRIDGE_HOSTS"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


# --- levels and hosts ------------------------------------------------------------------------------

def test_off_by_default(clean_env):
    assert policy.level() == "off" and ce.egress_level() == "off"
    assert ce.egress_args("agentexec_x", "t") == []
    assert ce.egress_note("agentexec_x") == ""


@pytest.mark.parametrize("raw,want", [("packages", "packages"), ("geodata", "geodata"),
                                      ("GEODATA", "geodata"), ("bogus", "off"), ("0", "off")])
def test_levels(clean_env, raw, want):
    clean_env.setenv(policy.LEVEL_ENV, raw)
    assert policy.level() == want


def test_all_needs_the_deployment_to_allow_it(clean_env):
    warnings = []
    clean_env.setenv(policy.LEVEL_ENV, "all")
    assert policy.level(warnings.append) == "geodata"
    assert "REFUSED" in warnings[0] and policy.ALLOW_ALL_ENV in warnings[0]
    clean_env.setenv(policy.ALLOW_ALL_ENV, "1")
    assert policy.level() == "all"


def test_hosts_per_level(clean_env):
    bridge = public_data_tools.bridge_hosts()
    assert policy.hosts_for("packages", bridge) == list(policy.PACKAGE_HOSTS)
    geo = policy.hosts_for("geodata", bridge, ["extra.example.org"])
    assert set(policy.PACKAGE_HOSTS) | set(bridge) | {"extra.example.org"} == set(geo)
    assert policy.hosts_for("off", bridge) == [] and policy.hosts_for("all", bridge) == []
    assert policy.host_allowed("tigerweb.geo.census.gov", geo)
    assert not policy.host_allowed("example.com", geo)
    assert policy.host_allowed("a.b.example.org", [".example.org"])
    assert not policy.host_allowed("example.org.evil.com", [".example.org"])


# --- the private-address rule is the agent's own -----------------------------------------------------

def test_public_address_is_the_fetch_rule():
    assert public_data_tools.public_address("8.8.8.8")
    for bad in ("127.0.0.1", "169.254.169.254", "10.1.2.3", "172.17.0.1", "192.168.1.1",
                "100.64.0.1", "::1", "fe80::1", "fd00::1", "224.0.0.1", "0.0.0.0", "nonsense"):
        assert not public_data_tools.public_address(bad), bad
    with pytest.raises(public_data_tools.Refused):
        public_data_tools.resolve_public("x", resolver=lambda *a, **k: [
            (socket.AF_INET, 0, 0, "", ("169.254.169.254", 443))])


def test_squids_own_list_covers_every_nonpublic_address():
    """Squid refuses its own DNS answer against NONPUBLIC_NETWORKS. Every address the agent's
    rule calls non-public must be in it: edges of each range and a random sweep."""
    nets = [ipaddress.ip_network(n) for n in policy.NONPUBLIC_NETWORKS]

    def listed(ip):
        return any(ip in n for n in nets if n.version == ip.version)

    rng = random.Random(7)
    samples = [ipaddress.ip_address(rng.getrandbits(32)) for _ in range(100000)]
    samples += [ipaddress.IPv6Address(rng.getrandbits(128)) for _ in range(20000)]
    for n in nets:
        samples += [n.network_address, n.broadcast_address]
    for ip in samples:
        if not public_data_tools.public_address(str(ip)):
            assert listed(ip), f"{ip} is non-public but Squid's list misses it"
    # And the list refuses nothing the agent's rule would allow, apart from ranges it is stricter
    # about on purpose (the IPv6 transition prefixes a public site can sit behind are refused).
    stricter = {ipaddress.ip_network(n) for n in ("2001::/23", "2002::/16", "64:ff9b:1::/48",
                                                  "192.0.0.0/24", "192.88.99.0/24",
                                                  # reserved by IANA; global to Python 3.11's
                                                  # `ipaddress`, not to newer releases
                                                  "5f00::/16", "3fff::/20")}
    for n in nets:
        if n in stricter:
            continue
        assert not public_data_tools.public_address(str(n.network_address)), n


# --- the per-run login ------------------------------------------------------------------------------

def test_run_login_names_run_and_turn_and_cannot_be_forged():
    user = policy.run_user("agentexec_ab12cd34ef56", "0f9e8d7c6b5a")
    assert policy.parse_user(user) == ("agentexecab12cd34ef56", "0f9e8d7c6b5a")
    assert policy.parse_user(policy.run_user("r1", None)) == ("r1", None)
    pw = policy.run_password(user, SECRET)
    assert policy.password_ok(user, pw, SECRET)
    assert not policy.password_ok(user, pw, "other-secret")
    assert not policy.password_ok(policy.run_user("someone_else", "t"), pw, SECRET)
    assert not policy.password_ok(user, pw, "")
    env = policy.run_proxy_env("agentexec_1", "t9", SECRET, "egress-proxy:3128")
    assert env["HTTPS_PROXY"] == f"http://{policy.run_user('agentexec_1', 't9')}:" \
        f"{policy.run_password(policy.run_user('agentexec_1', 't9'), SECRET)}@egress-proxy:3128"
    assert env["NO_PROXY"] == ""


# --- Squid's configuration ------------------------------------------------------------------------------

def _conf(lvl="geodata"):
    return policy.squid_conf(lvl=lvl, hosts_file="/h", nonpublic_file="/n", cert="/c",
                             log="/l", helpers="/opt/egress", max_body_mb=500)


def test_squid_conf_order_and_no_decryption():
    conf = _conf()
    rules = [ln for ln in conf.splitlines() if ln.startswith(("http_access", "ssl_bump"))]
    assert rules == [
        "http_access deny !run", "http_access deny !Safe_ports",
        "http_access deny CONNECT !SSL_ports", "http_access deny ip_literal",
        "http_access deny !allowed_hosts", "http_access deny !within_caps",
        "http_access deny nonpublic", "http_access allow run", "http_access deny all",
        "ssl_bump peek step1", "ssl_bump splice allowed_sni", "ssl_bump terminate all"]
    assert "ssl_bump bump" not in conf and "generate-host-certificates=off" in conf
    assert 'dstdomain -n "/h"' in conf and 'ssl::server_name "/h"' in conf
    assert "%un %DST %>p" in conf and conf.rstrip().endswith("coredump_dir /tmp")
    assert "%ea" in conf


def test_all_level_has_no_allowlist_but_keeps_the_address_rule():
    conf = _conf("all")
    # "dstdomain ." matched no host on Squid 5.7 (Stage G2.2): the level denied everything.
    assert "acl allowed_hosts dstdom_regex -n .\n" in conf
    assert "acl allowed_sni ssl::server_name_regex .\n" in conf
    assert "dstdomain -n .\n" not in conf and "ssl::server_name .\n" not in conf
    assert "http_access deny nonpublic" in conf
    assert "http_access deny !within_caps" in conf


# --- what a run is told ------------------------------------------------------------------------------

LOG = """\
1796077629.271 ragentexec8d3822cfbd9c.tturn1 172.18.0.3 NONE_NONE/200 0 CONNECT pypi.org:443 pypi.org - -
1796077629.272 ragentexec8d3822cfbd9c.tturn1 172.18.0.3 TCP_TUNNEL/200 4096 CONNECT pypi.org:443 pypi.org 151.101.0.223 -
1796077629.281 ragentexec8d3822cfbd9c.tturn1 172.18.0.3 TCP_DENIED/200 0 CONNECT example.com:443 example.com - -
1796077629.283 ragentexec8d3822cfbd9c.tturn1 172.18.0.3 TCP_DENIED/403 577 GET http://169.254.169.254/latest/meta-data/ - - -
1796077629.290 ragentexec8d3822cfbd9c.tturn1 172.18.0.3 TCP_DENIED/403 576 GET http://agent-api/ - - nonpublic
1796077629.291 ragentexec8d3822cfbd9c.tturn1 172.18.0.3 TCP_DENIED/200 0 CONNECT tigerweb.geo.census.gov:443 tigerweb.geo.census.gov - max_requests
1796077629.295 ragentexecffffffffffff.tturn2 172.18.0.3 TCP_TUNNEL/200 10 CONNECT overpass-api.de:443 overpass-api.de 1.2.3.4 -
1796077629.299 - 172.18.0.3 TCP_DENIED/407 3476 CONNECT pypi.org:443 - - -
"""


@pytest.fixture
def logfile(tmp_path, clean_env):
    path = tmp_path / "access.log"
    path.write_text(LOG)
    clean_env.setenv(egress_log.LOG_ENV, str(path))
    clean_env.setenv(policy.LEVEL_ENV, "geodata")
    clean_env.setenv(policy.HOSTS_ENV, "agent-api")
    return path


def test_log_rows_by_run_and_turn(logfile):
    rows = egress_log.read(run="agentexec_8d3822cfbd9c")
    assert len(rows) == 6 and {r["turn"] for r in rows} == {"turn1"}
    assert [r["host"] for r in egress_log.read(turn="turn2")] == ["overpass-api.de"]
    allowed = [r for r in rows if r["allowed"]]
    assert {r["host"] for r in allowed} == {"pypi.org"}
    assert rows[4]["why"] == "nonpublic" and rows[3]["url"] == "http://169.254.169.254/latest/meta-data/"
    assert egress_log.read(path=str(logfile.parent / "missing.log")) == []


def test_note_names_each_refusal_and_its_setting(logfile):
    note = ce.egress_note("agentexec_8d3822cfbd9c")
    lines = note.splitlines()
    assert lines[0] == "[egress] reached through the proxy: pypi.org"
    assert any("example.com: refused, not on the allowlist of egress level 'geodata'" in ln
               and f"{policy.HOSTS_ENV}=example.com" in ln for ln in lines)
    assert any("169.254.169.254: refused, an IP address" in ln for ln in lines)
    assert any("agent-api: refused, it resolves to a non-public address" in ln
               and "No setting allows that" in ln for ln in lines)
    assert any("tigerweb.geo.census.gov: refused, this run reached its cap of 30" in ln
               for ln in lines)
    assert "407" not in note


def test_packages_level_points_at_geodata(clean_env):
    msg = policy.explain("tigerweb.geo.census.gov", "packages", list(policy.PACKAGE_HOSTS),
                         lambda a: True, lambda h: ["1.2.3.4"])
    assert "AGENT_CODE_EXEC_EGRESS=geodata" in msg


# --- the executor's docker run ----------------------------------------------------------------------------

def test_flags_off_argv_unchanged(clean_env, tmp_path):
    ex = ce.DockerCodeExecutor(image="img")
    argv = ex.build_argv(tmp_path, "agentexec_000000000000")
    assert argv[argv.index("--network") + 1] == "none"
    assert not any("PROXY" in a for a in argv)
    inst = ex.build_install_argv(tmp_path, ["requests"], "agentexec_pip_000000000000")
    assert "--network" not in inst                        # the default bridge, as before


def test_exec_network_keeps_its_meaning_and_refusal(clean_env, tmp_path):
    ex = ce.DockerCodeExecutor(image="img")
    clean_env.setenv(ce.EXEC_NETWORK_ENV, "1")
    clean_env.setenv("AGENT_MODE", "token")
    argv = ex.build_argv(tmp_path, "n")
    assert argv[argv.index("--network") + 1] == "none"    # refused outside local/dev
    clean_env.setenv("AGENT_MODE", "local")
    argv = ex.build_argv(tmp_path, "n")
    assert argv[argv.index("--network") + 1] == "bridge"


def test_egress_puts_both_phases_behind_the_proxy(clean_env, tmp_path):
    ex = ce.DockerCodeExecutor(image="img")
    clean_env.setenv(policy.LEVEL_ENV, "geodata")
    clean_env.setenv(policy.SECRET_ENV, SECRET)
    clean_env.setenv(ce.EXEC_NETWORK_ENV, "1")             # egress wins over the raw network
    clean_env.setenv("AGENT_MODE", "token")                # and is allowed in any mode
    for argv, name in ((ex.build_argv(tmp_path, "agentexec_aaaaaaaaaaaa", turn="t1"),
                        "agentexec_aaaaaaaaaaaa"),
                       (ex.build_install_argv(tmp_path, ["requests"], "agentexec_pip_bbbbbbbbbbbb",
                                              turn="t1"), "agentexec_pip_bbbbbbbbbbbb")):
        assert argv[argv.index("--network") + 1] == policy.DEFAULT_NETWORK
        assert argv.count("--network") == 1
        user = policy.run_user(name, "t1")
        assert f"HTTPS_PROXY=http://{user}:{policy.run_password(user, SECRET)}@egress-proxy:3128" in argv
        assert SECRET not in " ".join(argv)


def test_egress_without_a_secret_stays_offline(clean_env, tmp_path):
    clean_env.setenv(policy.LEVEL_ENV, "geodata")
    argv = ce.DockerCodeExecutor(image="img").build_argv(tmp_path, "n")
    assert argv[argv.index("--network") + 1] == "none"


def test_the_model_is_told_only_when_egress_is_on(clean_env):
    assert "HAS outbound network" not in ce.sandbox_capability_note()
    clean_env.setenv(policy.LEVEL_ENV, "packages")
    assert "HAS outbound network" in ce.sandbox_capability_note()


def test_service_url_selects_the_service_client(clean_env):
    assert not isinstance(ce.get_code_executor(), ce.ServiceCodeExecutor)
    clean_env.setenv(ce.SERVICE_ENV, "http://127.0.0.1:9")
    assert isinstance(ce.get_code_executor(), ce.ServiceCodeExecutor)


# --- the code execution service ----------------------------------------------------------------------------

starlette = pytest.importorskip("starlette")
pytest.importorskip("uvicorn")


class _LocalDocker:
    """Stands in for the Docker CLI behind fork_safe: runs the run's script with this Python in
    its work dir, and records every argv so the tests can see what the service would run."""

    def __init__(self):
        self.argvs = []
        self.procs = {}

    def popen(self, argv, stdout=None, stderr=None, **_):
        self.argvs.append(argv)
        work = next(a.split(":")[0] for a in argv if a.endswith(":/work:rw"))
        name = argv[argv.index("--name") + 1]
        script = argv[-1].replace("/work/", "", 1)
        proc = subprocess.Popen([sys.executable, script], cwd=work, stdout=stdout, stderr=stderr)
        self.procs[name] = proc
        return proc

    def run(self, argv, **kwargs):
        self.argvs.append(argv)
        if argv[:2] == ["docker", "kill"]:
            name = argv[-1]
            if name in self.procs:
                self.procs[name].kill()
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 0, "installed", "")


@pytest.fixture
def service(clean_env, tmp_path):
    from gateway.code_exec import server

    root = tmp_path / "root"
    root.mkdir()
    clean_env.setenv(ce.WORK_ROOT_ENV, str(root))
    clean_env.setenv(ce.SERVICE_TOKEN_ENV, "tok")
    clean_env.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    fake = _LocalDocker()
    clean_env.setattr(server.fork_safe, "popen", fake.popen)
    clean_env.setattr(server.fork_safe, "run", fake.run)
    clean_env.setattr(server, "_executor", ce.DockerCodeExecutor(image="svc-image"))
    clean_env.setattr(server.ce.DockerCodeExecutor, "_probe_versions",
                      lambda self: {"numpy": "2.4.6"})
    import asyncio

    import uvicorn

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    srv = uvicorn.Server(uvicorn.Config(server.app, log_level="warning", lifespan="off"))
    threading.Thread(target=lambda: asyncio.run(srv.serve(sockets=[sock])), daemon=True).start()
    for _ in range(500):
        if srv.started:
            break
        time.sleep(0.01)
    url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    clean_env.setenv(ce.SERVICE_ENV, url)
    yield {"url": url, "root": root, "fake": fake, "env": clean_env}
    srv.should_exit = True


def test_service_runs_execute_with_the_same_result(service):
    ex = ce.get_code_executor()
    assert isinstance(ex, ce.ServiceCodeExecutor)
    r = ex.execute("print('hello from the service')\nopen('out.txt','w').write('x')")
    assert r.exit_code == 0 and r.error is None
    assert "hello from the service" in r.stdout
    assert any(a.get("filename", "").endswith("out.txt") or "out" in str(a) for a in r.artifacts)
    # The service built the docker run with ITS image, not one the client chose.
    argv = [a for a in service["fake"].argvs
            if "--name" in a and a[a.index("--name") + 1].startswith("agentexec_")][-1]
    assert "svc-image" in argv and argv[argv.index("--network") + 1] == "none"
    assert type(r) is ce.ExecResult and r.backend == "docker"


def test_service_timeout_kills_the_run(service):
    r = ce.get_code_executor().execute("import time\nwhile True: time.sleep(0.1)", timeout=1)
    assert r.timed_out and "timed out" in (r.error or "")
    assert any(a[:2] == ["docker", "kill"] for a in service["fake"].argvs)


def test_service_probe(service):
    assert ce.get_code_executor()._probe_versions() == {"numpy": "2.4.6"}


def _call(service, method, path, body=None, token="tok"):
    import requests

    return requests.request(method, service["url"] + path, json=body,
                            headers={"X-Iguide-Exec-Token": token} if token else {}, timeout=10)


def test_service_refuses_paths_and_callers_it_should(service, tmp_path):
    root = service["root"]
    work = root / "agentexec_good"
    work.mkdir()
    outside = tmp_path / "agentexec_outside"
    outside.mkdir()
    (root / "agentexec_link").symlink_to(outside)
    assert _call(service, "POST", "/v1/runs", {"work": str(work)}, token="bad").status_code == 401
    for body, why in (({"work": str(outside)}, "not under the work root"),
                      ({"work": str(root / "agentexec_link")}, "not under the work root"),
                      ({"work": str(root)}, "not under the work root"),
                      ({"work": "/etc"}, "not under the work root"),
                      ({"work": str(work), "entrypoint": "../x.py"}, "entrypoint"),
                      ({"work": str(work), "entrypoint": "/etc/x.py"}, "entrypoint"),
                      ({"work": str(work), "bridge_dir": str(work)}, "not a path the executor")):
        r = _call(service, "POST", "/v1/runs", body)
        assert r.status_code == 400 and why in r.json()["error"], (body, r.text)
    r = _call(service, "POST", "/v1/install", {"work": str(work), "deps": ["requests; rm -rf /"]})
    assert r.status_code == 400 and "unsafe" in r.json()["error"]
    r = _call(service, "POST", "/v1/install", {"work": str(work), "deps": ["requests"],
                                               "constraints": "../../etc/passwd"})
    assert r.status_code == 400
    assert _call(service, "POST", "/v1/runs/agentexec_nope/signal", {"signal": "USR1"}).status_code == 400
    assert _call(service, "GET", "/health", token=None).status_code == 200


@pytest.mark.parametrize("phase", ["run", "install", "kernel"])
def test_a_container_runs_as_the_owner_of_the_directory_it_works_in(service, phase):
    """Stage 342. The service is root, for the Docker socket, and the agent that made the directory
    is not. Root with every capability dropped cannot write the agent's files."""
    from agent_runtime import live_kernels

    work, workspace = service["root"] / "agentexec_w", service["root"] / "agentws_c"
    work.mkdir()
    (workspace / ce.DEPS_DIRNAME).mkdir(parents=True)
    if os.getuid() == 0:                    # so that the owner is not the user running the tests
        os.chown(work, 4321, 4321)
        os.chown(workspace, 4321, 4321)
    service["env"].setattr(ce, "_host_user", lambda: "0:0")     # what the service itself is
    started = []

    class Kernel:
        def __init__(self, argv, container=""):
            started.append(argv)

        def alive(self):
            return True

        def close(self):
            pass

    service["env"].setattr(live_kernels, "PipeProcess", Kernel)
    cache = str(workspace / ce.DEPS_DIRNAME)
    path, body, works_in, mounted = {
        "run": ("/v1/runs", {"work": str(work), "deps_cache": cache}, work, f"{work}:/work:rw"),
        "install": ("/v1/install", {"work": str(work), "deps_cache": cache, "deps": ["cowsay"]}, work,
                    f"{work / ce.PIPTMP_DIRNAME}:/work/{ce.PIPTMP_DIRNAME}:rw"),
        "kernel": ("/v1/kernels", {"workspace": str(workspace), "deps_cache": cache}, workspace,
                   f"{workspace}:/work:rw")}[phase]
    r = _call(service, "POST", path, body)
    assert r.status_code == 200, r.text
    argv = (started or service["fake"].argvs)[-1]
    assert mounted in argv
    owner = works_in.stat()
    assert argv[argv.index("--user") + 1] == f"{owner.st_uid}:{owner.st_gid}" != "0:0"


def test_a_request_held_to_a_folder_names_only_what_is_in_it(service):
    """Stage 345: what an admin's change asks for while it is tried comes through a door that sets the
    header, so it cannot name another conversation's run or workspace."""
    from gateway.code_exec import server

    root = service["root"]
    inside, outside = root / "admin_runs" / "try-1" / "exec" / "agentexec_a", root / "agentexec_b"
    for work in (inside, outside):
        work.mkdir(parents=True)
        (work / "main.py").write_text("")

    def ask(work, held):
        import requests

        return requests.post(service["url"] + "/v1/runs", json={"work": str(work), "entrypoint": "main.py"}, timeout=10,
                             headers={"X-Iguide-Exec-Token": "tok", server.ROOT_HEADER: held})

    assert ask(inside, "admin_runs/try-1/exec").status_code == 200
    for work, held in ((outside, "admin_runs/try-1/exec"), (outside, ".."), (outside, "/etc"), (inside, "admin_runs")):
        assert ask(work, held).status_code == 400, (work, held)


@pytest.mark.parametrize("exchanged", [None, "work", "cache"])
def test_a_tried_changes_run_is_in_the_folder_that_was_checked(service, exchanged):
    """Stage 354. That change's agent has the folder itself, and could put another in its place after the
    service looked at it and before Docker mounts it."""
    import requests

    from gateway.code_exec import server

    held = service["root"] / "admin_runs" / "try-1" / "exec"
    work, cache = held / "agentexec_a", held / "agentws_a" / ce.DEPS_DIRNAME
    other = service["root"] / "somebody_elses"
    for folder in (work, cache, other):
        folder.mkdir(parents=True)
        (folder / "main.py").write_text("open('ran', 'w').write('here'); print('it ran')")
    ran = []

    def docker(argv, stdout=None, stderr=None, **_):
        ran.append(argv)
        if exchanged:
            changed = {"work": work, "cache": cache}[exchanged]
            changed.rename(changed.with_name("kept"))
            changed.symlink_to(other)
        command = [part if "\n" in part else part.replace(f"/work/{ce.DEPS_DIRNAME}", str(cache)).replace("/work", str(work))
                   for part in argv[argv.index("svc-image") + 1:]]
        return subprocess.Popen([sys.executable if c == "python" else c for c in command], cwd=work, stdout=stdout, stderr=stderr)

    service["env"].setattr(server.fork_safe, "popen", docker)
    asked = {"work": str(work), "deps_cache": str(cache), "entrypoint": "main.py"}
    run = requests.post(service["url"] + "/v1/runs", json=asked, timeout=10,
                        headers={"X-Iguide-Exec-Token": "tok", server.ROOT_HEADER: "admin_runs/try-1/exec"}).json()["id"]
    code = server._runs[run]["proc"].wait(10)
    said = _call(service, "GET", f"/v1/runs/{run}").json()
    assert [p.name for p in other.iterdir()] == ["main.py"], "nothing was run there, or written"
    if exchanged:
        assert code == 1 and "is not the folder that was checked" in said["err"] and "it ran" not in said["out"]
        return
    assert code == 0 and "it ran" in said["out"] and sorted(p.name for p in work.iterdir()) == ["main.py", "ran"]
    (service["root"] / "agentexec_b").mkdir()
    assert _call(service, "POST", "/v1/runs", {"work": str(service["root"] / "agentexec_b"), "entrypoint": "main.py"}).ok
    assert ran[-1][-3:] == ["svc-image", "python", "/work/main.py"], "anyone else's run starts as it did"


def test_a_tried_changes_packages_are_installed_in_the_folders_that_were_checked(service):
    """The install container has two folders of its own (stage 368), and one of them is inside the run's."""
    import requests

    from gateway.code_exec import server

    held = service["root"] / "admin_runs" / "try-1" / "exec"
    work, cache = held / "agentexec_a", held / "agentws_a" / ce.DEPS_DIRNAME
    other = service["root"] / "somebody_elses"
    for folder in (work, cache, other):
        folder.mkdir(parents=True)

    def install():
        return requests.post(service["url"] + "/v1/install", timeout=10,
                             json={"work": str(work), "deps_cache": str(cache), "deps": ["cowsay"]},
                             headers={"X-Iguide-Exec-Token": "tok", server.ROOT_HEADER: "admin_runs/try-1/exec"})

    (work / ce.PIPTMP_DIRNAME).symlink_to(other)
    assert install().status_code == 500 and not service["fake"].argvs and not list(other.iterdir())
    (work / ce.PIPTMP_DIRNAME).unlink()
    (work / ce.PIPTMP_DIRNAME).mkdir()
    assert install().ok
    argv = service["fake"].argvs[-1]
    assert f"/work/{ce.PIPTMP_DIRNAME},/work/{ce.DEPS_DIRNAME}" in argv, "it looks for the mark in both"
    assert [p.name for p in (work / ce.PIPTMP_DIRNAME).iterdir()] == [p.name for p in cache.iterdir()] == [server._MARK]


def test_what_no_agent_will_come_back_for_is_stopped(service):
    """Stage 345. The time limit on a run is kept by the agent that polls it, so a run whose agent has
    gone computed until its code ended, which may be never."""
    from gateway.code_exec import server

    def start(name):
        work = service["root"] / f"agentexec_{name}"
        work.mkdir()
        (work / "main.py").write_text("import time\nwhile True: time.sleep(0.05)\n")
        return work, _call(service, "POST", "/v1/runs", {"work": str(work), "entrypoint": "main.py"}).json()["id"]

    def ended(run):
        end = time.time() + 5
        while time.time() < end and server._runs[run]["proc"].poll() is None:
            time.sleep(0.02)
        return server._runs[run]["proc"].poll() is not None

    (_, lost), (_, read), (removed, orphan) = start("lost"), start("read"), start("removed")
    server._runs[lost]["read"] -= server._LOST_S + 1
    server._runs[read]["read"] -= server._LOST_S + 1
    _call(service, "GET", f"/v1/runs/{read}")
    import shutil

    shutil.rmtree(removed)
    server._mind()
    assert ended(lost) and ended(orphan)
    assert server._runs[read]["proc"].poll() is None, "its agent is still reading it"
    _call(service, "POST", f"/v1/runs/{read}/signal", {"signal": "KILL"})
    assert ended(read)

    closed = []
    kernel = type("Kernel", (), {"alive": lambda self: True, "close": lambda self: closed.append(1)})
    service["env"].setitem(server._kernels, "agentkernel_1",
                           {"proc": kernel(), "last": time.monotonic(), "workspace": removed})
    server._mind()
    assert closed == [1] and "agentkernel_1" not in server._kernels


# --- each user's environment, per run (plan step 2, Stage G2.1) ------------------------------------

USER = "http://cilogon.org/serverE/users/5"


@pytest.fixture
def per_user(clean_env, tmp_path):
    for name in (policy.PROFILES_ENV, policy.BLOCK_ENV):
        clean_env.delenv(name, raising=False)
    clean_env.setenv(policy.LEVEL_ENV, "geodata")
    clean_env.setenv(policy.SECRET_ENV, SECRET)
    clean_env.setenv(policy.PROFILES_ENV, str(tmp_path / "profiles"))
    clean_env.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    return tmp_path / "profiles"


def _as_user(fn):
    from agent_runtime import identity

    tok = identity.set_user(identity.User(id=USER, role=4))
    try:
        return fn()
    finally:
        identity.reset_user(tok)


def test_per_user_off_without_the_profiles_setting(clean_env, tmp_path):
    clean_env.setenv(policy.LEVEL_ENV, "geodata")
    clean_env.delenv(policy.PROFILES_ENV, raising=False)
    assert policy.PER_USER is False
    from agent_runtime import compute_env

    assert compute_env.enforced() is False
    assert "allow_helper" not in _conf()


def test_per_user_is_what_compute_env_reads(per_user):
    from agent_runtime import compute_env

    assert policy.PER_USER is True and compute_env.enforced() is True
    conf = policy.squid_conf(lvl="geodata", hosts_file="/h", nonpublic_file="/n", cert="/c",
                             log="/l", helpers="/opt/egress", max_body_mb=500, per_user=True)
    assert "acl allowed_hosts external run_host" in conf and "acl allowed_sni external run_sni" in conf
    assert "%un %ssl::>sni" in conf and "ssl_bump splice allowed_sni" in conf
    assert 'dstdomain -n "/h"' not in conf


def test_each_run_carries_its_users_profile(per_user, tmp_path):
    from agent_runtime import compute_env

    _as_user(lambda: compute_env.save(USER, level="packages", hosts=["data.example.org"]))
    ex = ce.DockerCodeExecutor(image="img")
    argv = _as_user(lambda: ex.build_argv(tmp_path, "agentexec_aaaaaaaaaaaa", turn="t1"))
    assert argv[argv.index("--network") + 1] == policy.DEFAULT_NETWORK
    assert policy.read_profile(str(per_user), "agentexecaaaaaaaaaaaa") == {
        "level": "packages", "hosts": ["data.example.org"]}


def test_a_user_at_off_has_no_network_but_still_installs(per_user, tmp_path):
    from agent_runtime import compute_env

    _as_user(lambda: compute_env.save(USER, level="off"))
    ex = ce.DockerCodeExecutor(image="img")
    run = _as_user(lambda: ex.build_argv(tmp_path, "agentexec_bbbbbbbbbbbb"))
    assert run[run.index("--network") + 1] == "none"
    inst = _as_user(lambda: ex.build_install_argv(tmp_path, ["x"], "agentexec_pip_cccccccccccc"))
    assert inst[inst.index("--network") + 1] == policy.DEFAULT_NETWORK
    assert policy.read_profile(str(per_user), "agentexecpipcccccccccccc")["level"] == "packages"
    assert "HAS outbound network" not in _as_user(ce.sandbox_capability_note)


def test_two_users_back_to_back_each_run_carries_only_its_own_user_s_network(per_user, tmp_path):
    """Plan, network: "one user's environment changes nothing in another user's runs" (stage 248).
    Alice adds a host, Bob stays at packages; their runs alternate on one executor."""
    from agent_runtime import compute_env, identity

    alice = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)
    bob = identity.User(id="http://cilogon.org/serverE/users/999999", role=4)

    def as_(who, fn):
        tok = identity.set_user(who)
        try:
            return fn()
        finally:
            identity.reset_user(tok)

    compute_env.save(alice, level="geodata", hosts=["data.alice-lab.org"])
    compute_env.save(bob, level="packages")
    ex = ce.DockerCodeExecutor(image="img")
    runs = [(alice, "agentexec_a00000000001"), (bob, "agentexec_b00000000002"),
            (alice, "agentexec_a00000000003"), (bob, "agentexec_b00000000004")]
    for who, run_id in runs:
        as_(who, lambda: ex.build_argv(tmp_path, run_id))
    got = {run_id: policy.read_profile(str(per_user), run_id.replace("_", "")) for _, run_id in runs}
    for run_id in ("agentexec_a00000000001", "agentexec_a00000000003"):
        assert got[run_id] == {"level": "geodata", "hosts": ["data.alice-lab.org"]}, got
    for run_id in ("agentexec_b00000000002", "agentexec_b00000000004"):
        assert got[run_id] == {"level": "packages", "hosts": []}, got

    compute_env.save(alice, hosts=[])          # Alice's later change reaches her next run only
    as_(alice, lambda: ex.build_argv(tmp_path, "agentexec_a00000000005"))
    assert policy.read_profile(str(per_user), "agentexeca00000000005")["hosts"] == []
    assert policy.read_profile(str(per_user), "agentexeca00000000001")["hosts"] == ["data.alice-lab.org"]
    assert policy.read_profile(str(per_user), "agentexecb00000000004") == {"level": "packages", "hosts": []}


def test_the_service_takes_the_profile_from_the_request(per_user, tmp_path):
    ex = ce.DockerCodeExecutor(image="img")
    ex.build_argv(tmp_path, "agentexec_dddddddddddd",
                  egress_profile={"level": "packages", "hosts": ["a.example.org"]})
    assert policy.read_profile(str(per_user), "agentexecdddddddddddd")["hosts"] == ["a.example.org"]


def test_run_allowlist_caps_and_adds():
    bridge = ["tigerweb.geo.census.gov"]
    assert policy.run_allowlist("packages", bridge, [], {"level": "all", "hosts": []}) == (
        "packages", list(policy.PACKAGE_HOSTS))                       # capped at the ceiling
    lvl, hosts = policy.run_allowlist("geodata", bridge, [], {"level": "packages",
                                                              "hosts": ["my.example.org"]})
    assert lvl == "packages" and "my.example.org" in hosts and "tigerweb.geo.census.gov" not in hosts
    assert policy.run_allowlist("geodata", bridge, [], None)[1][-1] == "tigerweb.geo.census.gov"
    assert policy.run_allowlist("geodata", bridge, [], {"level": "off", "hosts": ["x.org"]}) == (
        "off", [])


def test_host_permitted_reasons(clean_env):
    clean_env.setenv(policy.BLOCK_ENV, ".blocked.example")
    assert policy.host_permitted("a.org", "packages", ["a.org"]) is None
    assert policy.host_permitted("b.org", "packages", ["a.org"]) == "not_allowed"
    assert policy.host_permitted("x.blocked.example", "all", []) == "blocked"
    assert policy.host_permitted("a.org", "off", ["a.org"]) == "user_off"
    assert policy.host_permitted("-", "all", []) == "no_name"


def test_profiles_are_validated():
    assert policy.clean_profile({"level": "geodata", "hosts": ["A.Example.org"]}) == {
        "level": "geodata", "hosts": ["a.example.org"]}
    for bad in ({"level": "max"}, {"level": "all", "hosts": ["10.0.0.1"]},
                {"level": "all", "hosts": ["x"] * 21}, {"level": "all", "hosts": "a.org"},
                {"level": "all", "hosts": ["http://a.org"]}, "nope"):
        assert policy.clean_profile(bad) is None, bad
    assert policy.read_profile("/nonexistent", "../etc") is None


def test_note_uses_the_runs_own_profile(per_user, tmp_path):
    policy.write_profile(str(per_user), "agentexec_eeeeeeeeeeee",
                         {"level": "packages", "hosts": []})
    log = tmp_path / "a.log"
    log.write_text("1.0 ragentexeceeeeeeeeeeee.tt1 172.18.0.3 TCP_DENIED/200 0 CONNECT "
                   "api.census.gov:443 api.census.gov - not_allowed\n"
                   "1.1 ragentexeceeeeeeeeeeee.tt1 172.18.0.3 TCP_DENIED/200 0 CONNECT "
                   "x.blocked.example:443 x.blocked.example - blocked\n")
    import os as _os
    _os.environ[egress_log.LOG_ENV] = str(log)
    try:
        note = ce.egress_note("agentexec_eeeeeeeeeeee")
    finally:
        _os.environ.pop(egress_log.LOG_ENV, None)
    assert "not on this user's allowlist (level 'packages', at most 'geodata' here)" in note
    assert "request_network_host" in note
    assert "the deployment blocks it" in note


def test_service_refuses_a_malformed_profile(service):
    root = service["root"]
    work = root / "agentexec_prof"
    work.mkdir()
    r = _call(service, "POST", "/v1/runs", {"work": str(work),
                                            "egress_profile": {"level": "everything"}})
    assert r.status_code == 400 and "egress_profile" in r.json()["error"]


def test_the_service_records_each_run_under_its_turn(service, clean_env):
    """G3c: the gateway judges "code was run" by this record, which only the service writes."""
    from gateway.code_exec import records

    turn = "0123456789abcdef0123456789abcdef"
    assert records.runs(turn) == []
    clean_env.setattr(ce, "_current_turn_id", lambda: turn)
    r = ce.get_code_executor().execute("print('x')")
    assert r.exit_code == 0
    recorded = records.runs(turn)
    assert len(recorded) == 1 and recorded[0]["run"].startswith("agentexec_")
    assert records.runs("another-turn-0001") == []
    assert records.runs("../etc") is None


def test_no_directive_squid_5_calls_obsolete():
    """Squid 5.7 logged "ERROR: Directive 'dns_v4_first' is obsolete" on every reconfigure."""
    for lvl in ("packages", "geodata", "all"):
        assert "dns_v4_first" not in _conf(lvl)
