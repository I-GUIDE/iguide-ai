"""In a release, code in the sandbox has no network, and says so when it looks for one (stage 368).

Code that needs a network runs on the user's JupyterHub. Under test: under each release's profile, no
container with a user's or the agent's code in it has a network, whatever else is configured; the one
container that has one runs pip alone, on ready-made packages, and is given no file of the
conversation's; a run that looked for a network, and an install that found no package, say so first, in
the words that each library and pip really print; and the model is then told what can help, by the
plugins that have it.

No container starts here: ``fork_safe`` is replaced. ``test_gateway_egress.py`` has the code execution
service, which builds the same arguments.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from agent_runtime import code_execution as ce
from agent_runtime import compute_env, file_store, identity, langchain_exec_tools, plugins
from agent_runtime import sandboxed_plugins as sp
from agent_runtime.plugins import TurnContext, catalog
from agent_runtime.plugins import profile as prof
from agent_runtime.plugins.packages.platform_jupyter import hub_auth, hub_kernel, hub_run

ROOT = Path(__file__).resolve().parents[2]
SESSION = "conv-offline"
IMAGE = "img:offline"
ALICE = identity.User(id="http://cilogon.org/serverE/users/7", role=4, credential="header.payload.sig")
#: 1.0, the beta before it, and 1.2 as the plan has it: 1.0 with a JupyterHub per user.
RELEASES = ["production", "beta", "with a hub"]


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    for name in (*prof.SETTINGS, *prof.RIGHTS.values(), "AGENT_PROFILE", "AGENT_PLUGINS_DISABLED", ce.EXEC_NETWORK_ENV,
                 ce.SERVICE_ENV, "AGENT_CODE_EXEC_EGRESS_SECRET", "AGENT_CODE_EXEC_EGRESS_PROFILES", ce.PREINSTALLED_ENV,
                 "AGENT_PLATFORM_JUPYTER_URL", "AGENT_PLATFORM_JUPYTER_AUTH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv(ce.WORK_ROOT_ENV, str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.setattr(ce, "_probe_cache", {IMAGE: {"numpy": "2.4.6"}})
    plugins.reset_registry()
    catalog.clear_cache()
    hub_auth.forget()
    session, user = file_store.set_session(SESSION), identity.set_user(ALICE)
    yield monkeypatch
    identity.reset_user(user)
    file_store.reset_session(session)
    hub_auth.forget()
    plugins.reset_registry()
    catalog.clear_cache()


@pytest.fixture
def released(env, tmp_path):
    """Start as a deployment with this release's profile does."""
    def start(name):
        if name == "with a hub":
            body = json.loads((prof.DIRECTORY / "production.json").read_text(encoding="utf-8"))
            body["plugins"]["disabled"].remove("platform_jupyter")
            body["settings"]["AGENT_NOTEBOOK_KERNEL"] = "hub"
            name = str(tmp_path / "hub.json")
            Path(name).write_text(json.dumps(body), encoding="utf-8")
            env.setenv("AGENT_PLATFORM_JUPYTER_URL", "http://127.0.0.1:9")
            env.setenv("AGENT_PLATFORM_JUPYTER_AUTH", "jwt")
        env.setenv("AGENT_PROFILE", name)
        plugins.reset_registry()
        reg = plugins.registry()
        for setting, value in reg.profile.environment().items():
            env.setenv(setting, value)
        return reg

    return start


@pytest.fixture
def docker(monkeypatch):
    return Docker(monkeypatch)


class Docker:
    """``docker`` as an executor calls it. ``pip`` and ``code`` are what the two containers end with; ``argvs``
    has what each was started with, and ``held`` the files that the install container could see."""

    def __init__(self, monkeypatch):
        self.argvs, self.held = [], []
        self.pip = self.code = (0, "", "")
        monkeypatch.setattr(ce.fork_safe, "run", self.run)
        monkeypatch.setattr(ce.fork_safe, "popen", self.popen)

    @property
    def executor(self):
        return ce.DockerCodeExecutor(image=IMAGE)

    @property
    def service(self):
        """The same with the code execution service between, for the install."""
        ex = ce.ServiceCodeExecutor(url="http://code-exec:5057", image=IMAGE)
        ex._client = SimpleNamespace(call=lambda method, path, **kw: dict(zip(("returncode", "stdout", "stderr"), self.pip)))
        return ex

    def run(self, argv, **kw):
        if argv[:2] != ["docker", "run"]:              # it asks for the image's digest too
            return subprocess.CompletedProcess(argv, 1, "", "")
        self.argvs.append(argv)
        for folder in (m.split(":")[0] for m in mounts(argv)):
            self.held += [p.name for p in Path(folder).rglob("*") if p.is_file()]
        return subprocess.CompletedProcess(argv, *self.pip)

    def popen(self, argv, stdout=None, stderr=None, **kw):
        self.argvs.append(argv)
        code = self.code

        class Container:
            pid, returncode = 1, code[0]

            def wait(self, timeout=None):
                return code[0]

            poll = wait

            def kill(self):
                pass

        for stream, text in zip((stdout, stderr), code[1:]):
            stream.write(text.encode())
            stream.flush()
        return Container()


def mounts(argv):
    return [value for flag, value in zip(argv, argv[1:]) if flag == "-v"]


def networks(argv):
    return [value for flag, value in zip(argv, argv[1:]) if flag == "--network"]


# --- which containers have a network -----------------------------------------------------------

@pytest.mark.parametrize("release", RELEASES)
def test_in_a_release_no_container_with_code_in_it_has_a_network(release, released, env, tmp_path):
    # Everything else that a network needs is there: the proxy's settings, a user who chose a level and a
    # host while there was one to choose, a tool that declares it, and the developer's switch.
    env.setenv("AGENT_CODE_EXEC_EGRESS", "all")
    env.setenv("AGENT_CODE_EXEC_EGRESS_SECRET", "s3cret-for-tests")
    env.setenv("AGENT_CODE_EXEC_EGRESS_PROFILES", str(tmp_path / "profiles"))
    env.setenv(ce.EXEC_NETWORK_ENV, "1")
    env.setenv("AGENT_CODE_EXEC_EGRESS_ALLOW_ALL", "1")
    compute_env.save(ALICE, level="all", hosts=["data.example.org"])
    declares = {"network": {"hosts": ["data.example.org"]}}
    ex = ce.DockerCodeExecutor(image=IMAGE)

    def started():
        profile, _ = sp.run_network(declares)
        run, kernel = ex.build_argv(tmp_path, "n"), ex.build_kernel_argv(tmp_path, "n", "")
        with ce.plugin_run_network(profile):
            return [run, kernel, ex.build_argv(tmp_path, "n")]

    assert all(networks(argv) == ["iguide-codeexec"] for argv in started()), "it takes all that to give code one"
    env.delenv("AGENT_CODE_EXEC_EGRESS")             # one that says otherwise than the profile stops the boot
    released(release)
    assert all(networks(argv) == ["none"] for argv in started())
    assert ex.build_argv(tmp_path, "n")[-3:] == [IMAGE, "python", "/work/script.py"]


def test_the_proxy_for_a_network_that_no_release_gives_is_not_started_with_the_gateway():
    """It exits without its secret, so on a gateway with no network for code it restarted for ever."""
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    assert services["egress-proxy"]["profiles"] == ["egress"] and "gateway" in services["code-exec"]["profiles"]
    assert not [name for name, s in services.items() if "egress-proxy" in (s.get("depends_on") or [])]


@pytest.mark.parametrize("session", [None, f"{SESSION}::codeexec"])
def test_what_has_a_network_runs_pip_alone_and_sees_no_file_of_the_users(docker, session, tmp_path):
    upload = tmp_path / "people.csv"
    upload.write_text("name\nalice\n")
    if session:
        (ce.session_workspace_dir(session) / "notes.md").write_text("mine")
    got = docker.executor.execute("import xarray\nprint(open('people.csv').read())", dependencies=["xarray"],
                                  input_files=[{"source": str(upload), "dest": "people.csv"}], session=session)
    assert got.ok, got.error
    install, run = docker.argvs
    assert install[install.index(IMAGE) + 1:] == [
        "pip", "install", "--no-cache-dir", "--upgrade", "--only-binary=:all:", "--target", "/work/.deps",
        "--constraint", "/work/.piptmp/image-constraints.txt", "xarray"]
    assert [m.split(":", 1)[1] for m in mounts(install)] == ["/work/.piptmp:rw", "/work/.deps:rw"]
    assert docker.held == ["image-constraints.txt"]
    assert networks(run) == ["none"]


# --- what a run says ---------------------------------------------------------------------------

#: What each library printed in the sandbox's image with ``--network none``.
LOOKED = [
    "urllib.error.URLError: <urlopen error [Errno -3] Temporary failure in name resolution>",
    "requests.exceptions.ConnectionError: HTTPSConnectionPool(host='api.census.gov', port=443): Max retries exceeded "
    "with url: / (Caused by NameResolutionError(\"HTTPSConnection(host='api.census.gov', port=443): Failed to resolve "
    "'api.census.gov' ([Errno -3] Temporary failure in name resolution)\"))",
    "OSError: [Errno 101] Network is unreachable",
    "rasterio.errors.RasterioIOError: CURL error: Could not resolve host: data.example.org",
    "fiona.errors.DriverError: Failed to open dataset (flags=68): /vsicurl/https://data.example.org/a.shp",
]


@pytest.mark.parametrize("printed", LOOKED)
def test_a_run_that_looked_for_a_network_says_first_that_there_is_none(docker, printed):
    docker.code = (1, "", f"Traceback (most recent call last):\n{printed}\n")
    got = docker.executor.execute("x = 1")
    assert got.no_network and got.to_dict()["no_network"] is True
    assert got.stderr.startswith(f"[{ce.NO_NETWORK}]\nTraceback") and printed in got.stderr
    # Code that catches the error and prints it, or goes on without the data, has met it too.
    docker.code = (0, f"could not load: {printed}\n", "")
    got = docker.executor.execute("x = 1")
    assert got.ok and got.no_network and got.stderr == f"[{ce.NO_NETWORK}]"


def test_other_runs_say_nothing_of_it(docker):
    for end in ((0, "42\n", ""), (1, "", "FileNotFoundError: [Errno 2] No such file or directory: 'a.csv'"),
                (1, "", "ConnectionRefusedError: [Errno 111] Connection refused"),
                (1, "", "fiona.errors.DriverError: Failed to open dataset (flags=68): roads.shp")):
        docker.code = end
        got = docker.executor.execute("x = 1")
        assert not got.no_network and "no_network" not in got.to_dict() and (got.stdout, got.stderr) == end[1:]


def test_only_code_that_really_has_no_network_is_told_so(env, docker, tmp_path):
    docker.code = (1, "", LOOKED[0])
    told = lambda: docker.executor.execute("x = 1").no_network  # noqa: E731
    assert told()
    env.setenv("AGENT_CODE_EXEC_EGRESS", "packages")
    env.setenv("AGENT_CODE_EXEC_EGRESS_SECRET", "s3cret-for-tests")
    assert not told(), "the proxy's own note names each host it refused"
    env.setenv("AGENT_CODE_EXEC_EGRESS_PROFILES", str(tmp_path / "profiles"))
    compute_env.save(ALICE, level="off")
    assert told(), "someone who chose none has none"
    env.setenv("AGENT_CODE_EXEC_EGRESS", "off")
    env.setenv("AGENT_MODE", "local")
    env.setenv(ce.EXEC_NETWORK_ENV, "1")
    assert not told(), "on a developer's own network the host is what failed"


def test_the_servers_own_python_is_not_offline():
    got = ce.LocalSubprocessExecutor().execute("raise OSError(101, 'Network is unreachable')")
    assert "Network is unreachable" in got.stderr and not got.no_network and "[" not in got.stderr.split("\n")[0]


#: The end of pip's answer. The words are the same for a name that nobody has, for a package that would have
#: to be built, and for a registry that it could not reach.
UNKNOWN = ("ERROR: Could not find a version that satisfies the requirement richdem (from versions: none)\n"
           "ERROR: No matching distribution found for richdem\n")
UNREACHED = ("WARNING: Retrying (Retry(total=0, connect=None, read=None, redirect=None, status=None)) after connection "
             "broken by 'NewConnectionError('<pip._vendor.urllib3.connection.HTTPSConnection object>: Failed to establish "
             "a new connection: [Errno -3] Temporary failure in name resolution')': /simple/richdem/\n" + UNKNOWN)
CONFLICT = "ERROR: Cannot install numpy<2 because these package versions have conflicting dependencies.\n"


@pytest.mark.parametrize("pip, said", [(UNKNOWN, "installed here as ready-made wheels"),
                                       (UNREACHED, "the package registry could not be reached"), (CONFLICT, None)])
def test_a_failed_install_says_which_of_three_it_was(docker, pip, said):
    docker.pip = (1, "", pip)
    got = docker.executor.execute("import richdem", dependencies=["richdem"])
    assert got.error == ce.INSTALL_FAILED and not got.ok and len(docker.argvs) == 1, "the code did not run"
    assert not got.no_network, "pip had a network; its words are not the code's"
    if said:
        assert got.stderr.startswith("[richdem: ") and said in got.stderr.splitlines()[0]
        assert ("the names may well be right" in got.stderr.lower()) == (pip is UNREACHED)
    else:
        assert got.stderr == pip.strip() or got.stderr == pip


@pytest.mark.parametrize("code, declared", [("import richdem", ["richdem"]), ("import geopandas", None)])
def test_nothing_says_that_a_package_is_there_when_its_install_failed(docker, code, declared):
    """``installed`` listed it all the same, and an undeclared one was "installed imports you did not declare"."""
    assert docker.executor.execute(code, dependencies=declared).installed == [code.split()[1]], "where it worked"
    docker.pip = (1, "", UNKNOWN)
    got = docker.executor.execute(code, dependencies=declared)
    assert got.error == ce.INSTALL_FAILED and got.installed == [] and "installed imports" not in got.stderr


@pytest.mark.parametrize("by", ["executor", "service"])
def test_a_name_that_nobody_has_leaves_the_conversations_packages_alone(docker, by):
    """The whole cache was thrown away, so one wrong name cost every package installed before it."""
    cache = ce.workspace_deps_dir(SESSION)
    (cache / "xarray").mkdir()
    installs = lambda: getattr(docker, by).execute("import richdem", dependencies=["richdem"], session=SESSION)  # noqa: E731
    docker.pip = (1, "", UNKNOWN)
    assert installs().error == ce.INSTALL_FAILED and [p.name for p in cache.iterdir()] == ["xarray"]
    docker.pip = (1, "", "ERROR: Could not install packages due to an OSError: [Errno 28] No space left on device\n")
    assert installs().error == ce.INSTALL_FAILED and not list(cache.iterdir()), "one that stopped half-way is"


# --- and what can help -------------------------------------------------------------------------

def test_what_a_result_says_its_code_went_without():
    said = lambda got: ce.went_without({"content": got if isinstance(got, str) else json.dumps(got)})  # noqa: E731
    assert said({"ok": False, "no_network": True}) == "network"
    assert said({"ok": False, "error": ce.INSTALL_FAILED}) == "package"
    assert said({"ok": False, "error": f"installing ['richdem'] failed: {ce.INSTALL_FAILED}. [richdem: …]"}) == "package"
    for other in ({"ok": True}, {"error": None}, {"no_network": "yes"}, ["no_network"], "no_network", ""):
        assert said(other) is None
    assert ce.went_without({}) is None


@pytest.fixture
def ran(docker):
    """What ``execute_code`` answers, as the model gets it."""
    tool, = [t for t in langchain_exec_tools.make_code_execution_tools(docker.executor, session_id=SESSION)
             if t.name == "execute_code"]

    def run(code=(0, "", ""), pip=(0, "", "")):
        docker.code, docker.pip = code, pip
        return {"content": tool.invoke({"code": "import richdem", "dependencies": ["richdem"]})}

    return run


@pytest.mark.parametrize("release, network, package", [
    ("production", ["public_data"], []), ("with a hub", ["platform_jupyter", "public_data"], ["platform_jupyter"])])
def test_the_model_is_told_what_can_help(release, network, package, released, ran, env):
    reg = released(release)
    ctx = TurnContext(peer="analyze", thread_id=SESSION, handles={"single_loop": True})
    call = {"name": "execute_code", "args": {}, "id": "c"}
    notes = lambda result: dict(reg.result_notes(call, result, ctx))  # noqa: E731
    looked, unknown = ran(code=(1, "", LOOKED[0])), ran(pip=(1, "", UNKNOWN))
    assert sorted(notes(looked)) == network and sorted(notes(unknown)) == package
    assert notes(ran()) == {}
    # A note names tools that this turn has.
    has = {t.name for t in reg.resolve_tools(ctx)}
    named = {"public_data": {"fetch_public_data"}, "platform_jupyter": {hub_run.TOOL}}
    for plugin, text in notes(looked).items():
        assert named[plugin] <= has and all(tool in text for tool in named[plugin])
    if package:
        assert {"hub_shell", hub_run.TOOL} <= has and "hub_shell" in notes(unknown)["platform_jupyter"]
    env.setenv("AGENT_PUBLIC_FETCH", "0")
    assert "public_data" not in notes(looked)


def test_someone_without_a_hub_is_not_told_of_one(released, ran):
    reg = released("with a hub")
    ctx = TurnContext(peer="analyze", thread_id=SESSION, handles={"single_loop": True})
    looked = ran(code=(1, "", LOOKED[0]))
    told = lambda: "platform_jupyter" in dict(reg.result_notes({"name": "execute_code"}, looked, ctx))  # noqa: E731
    assert told()
    hub_auth._remember("http://127.0.0.1:9", ALICE.credential, "the hub did not accept the sign-in", hub_auth.time.time())
    assert hub_kernel.allowed() == "the hub did not accept the sign-in" and not told()
    hub_auth.forget()
    assert told()
    nobody = identity.set_user(identity.User(id=ALICE.id, role=4))
    try:
        assert not told(), "no platform sign-in came with this request"
    finally:
        identity.reset_user(nobody)


def test_a_users_own_tool_passes_it_on(docker, monkeypatch):
    """Its result is its author's, so this is said beside it, by the host."""
    from rag_pipeline.tests.test_sandboxed_plugins import package

    monkeypatch.setattr(sp, "_executor", lambda: docker.executor)
    tool = sp.make_tool({"name": "word-count", "author": "alice", "verification": {}}, package(), SESSION)
    docker.code = (1, "", LOOKED[0])
    got = json.loads(tool.invoke({"text": "a b"}))
    assert got["ok"] is False and got["no_network"] is True and ce.went_without({"content": json.dumps(got)}) == "network"
    # A tool that answers all the same, that it could not fetch its data.
    row = {"ok": True, "result": {"error": "no data"}}
    docker.code = (0, f"{LOOKED[0]}\n{sp.RESULT_MARK}{json.dumps([row])}\n", "")
    got = json.loads(tool.invoke({"text": "a b"}))
    assert got["result"] == {"error": "no data"} and got["no_network"] is True
    docker.code = (1, "", "ValueError: no")
    assert "no_network" not in json.loads(tool.invoke({"text": "a b"}))
