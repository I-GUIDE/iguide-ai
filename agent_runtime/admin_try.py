"""Try a change before anyone merges it (architecture stage 345).

A run ends with a change and a grade, and a grade says the change breaks nothing, not that it does
what the admin asked. Until this stage the only way to find that out was to merge and deploy it.
``start`` builds the change again from the run's kept patch and starts a second agent from it beside
this one, and the page opens on that agent through ``relay``.

**The change is not reviewed yet, so its agent is given nothing worth taking.** It starts without a
secret (``environment``), on empty stores of its own, and calls models, search and code runs
through a door this process holds (``admin_door``). In a deployment it runs in a container of the
agent's image with no network, no capabilities and a read-only checkout, as the grade does, and
answers on a Unix socket. In local mode it is a process of the developer's own, as the grade is
there. The admin's credentials stop here: ``relay`` passes on neither a cookie nor a key.

A change to the page itself is built as well (``_build_page``, stage 349), and the page is what a
browser shows of the try: held in a frame without an origin, so it cannot act as the admin either.

One try per admin and ``MAX_TRIES`` in all. A try ends when it is stopped, after ``IDLE_S`` without
a request, after ``LIFE_S``, or when this process goes away (the boot watches the door). Nothing it
stored is kept.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Tuple
from urllib.parse import quote, urlsplit

from agent_runtime import admin_door, admin_frontend, admin_gate, admin_run, fork_safe, turn_control

logger = logging.getLogger(__name__)

IDLE_S = 30 * 60
LIFE_S = 4 * 3600
START_S = 240                        # the agent imports its whole toolset before it answers
MAX_TRIES = 2
LOG_CHARS = 6000
SERVICE_ENV = "AGENT_CODE_EXEC_SERVICE_URL"

#: What makes this process the deployment: who may call it, its stores, its gateway, its own admin
#: mode. A try is none of these.
_DEPLOYMENTS = re.compile(
    r"^(AGENT_(ADMIN|CHAT|DEV|GATEWAY|GITHUB|KB_DB|LOCAL_PLUGINS|MIN_ROLE|MODE$|NOTEBOOK_KERNEL$|"
    r"PERSISTENT|PLATFORM_JUPYTER|POOL|PUBLIC_BASE|TOKEN|USAGE)|AWS_|DEMO_|GIT_|IGUIDE_|JWT_|MINIO_|"
    r"NEO4J_|OPENSEARCH_(NODE|USER)|PLATFORM_REDIRECT|WERKZEUG_)")
#: What a container is given of the rest: the agent's settings, and nothing of this host.
_SETTINGS = re.compile(
    r"^(AGENT|ANVILGPT|GDAL|LLM|LOG|LUMEN|MCP|OPENAI|OPENSEARCH|OVERPASS|PLATFORM|PROJ|QGIS|"
    r"RS_EMBED|SEARCH|SEMANTIC|SPATIAL|USE|VLLM)_")
_URL_WITH_LOGIN = re.compile(r"://[^/@\s]+@")


@dataclass
class Try:
    job: str
    owner: str
    round: int
    tree: str                        # the change it runs, as a git tree
    state: str = "preparing"         # preparing, starting, ready, stopped, failed
    error: str = ""
    log: str = ""
    root: Optional[Path] = None
    container: str = ""
    #: The page as the change has it: ``""`` where the change leaves it alone, ``building``, ``built``,
    #: or ``failed``, with what the build said in ``page_log``.
    page: str = ""
    page_log: str = ""
    #: Lets the browser that started the try read the try's files, and nothing else: an image and a
    #: download link carry no API key.
    files_pass: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    started: float = field(default_factory=time.time)
    used: float = field(default_factory=time.time)
    over: threading.Event = field(default_factory=threading.Event)

    def going(self) -> bool:
        return self.state in ("preparing", "starting", "ready")

    def socket(self) -> Path:
        return Path(self.root or "") / "run" / "agent.sock"


_TRIES: Dict[str, Try] = {}          # by owner: one each, the last one kept to say how it ended
_LOCK = threading.Lock()


# --- what the page asks --------------------------------------------------------------------------

def no_place() -> str:
    """Why no change can be tried on this deployment, or ``""``."""
    import socket

    from agent_runtime import deployment_mode

    if not hasattr(socket, "AF_UNIX"):
        return "Trying a change needs Unix sockets, which this system does not have."
    if (os.getenv(admin_gate.IMAGE_ENV) or "").strip():
        if (os.getenv(SERVICE_ENV) or "").strip():
            return ("Here the code execution service starts the containers, and it cannot start one for "
                    "a try yet.")
        return "" if shutil.which("docker") else "Docker is not available where the agent runs."
    if not deployment_mode.is_local():
        return (f"{admin_gate.IMAGE_ENV} is not set: a deployment tries a change in a container of the "
                "agent's image.")
    return ""


def why_not(record: Mapping[str, Any]) -> str:
    """Why this run's change cannot be tried now, in words for the page, or ``""``."""
    if record.get("state") in ("queued", "cloning", "working"):
        return "The change is still being made. It can be tried as soon as it is written."
    if not admin_run._patch_path(str(record.get("id"))).is_file():
        return "This run has no change to try."
    return no_place()


def missing() -> List[str]:
    """What this deployment's agent has and a try does not: services that take a secret the door
    holds no proxy for. The page says so, since a tool that finds nothing there would mislead."""
    out = []
    if (os.getenv("NEO4J_CONNECTION_STRING") or os.getenv("NEO4J_URI") or "").strip():
        out.append("the knowledge graph")
    if (os.getenv("AGENT_KB_DB") or "").strip() in ("1", "true", "yes", "on"):
        out.append("the agent's own knowledge-base record")
    if (os.getenv("AGENT_PLATFORM_JUPYTER_URL") or "").strip():
        out.append("JupyterHub")
    return out


def view(job_id: str, owner: str) -> Optional[Dict[str, Any]]:
    """Where trying this run's change stands, or None when ``owner`` has no such run."""
    record = admin_run.get(job_id, owner)
    if record is None:
        return None
    out: Dict[str, Any] = {"state": "none", "why_not": why_not(record), "missing": missing(),
                           "task": str(record.get("task") or "").strip().split("\n")[0][:200]}
    trial = _TRIES.get(owner)
    if trial is not None and trial.job == job_id:
        out.update(state=trial.state, error=trial.error, log=trial.log, round=trial.round,
                   started=trial.started, current=trial.tree == record.get("tree"),
                   page=trial.page, page_log=trial.page_log)
    return out


def page_file(job_id: str, owner: str, name: str) -> Optional[Path]:
    """A file of the changed page, or None. The folder is the build's to write, so a link out of it is
    no file of the page's."""
    trial = _TRIES.get(owner)
    if trial is None or trial.job != job_id or trial.state != "ready" or trial.page != "built":
        return None
    root = (Path(trial.root or "") / "page").resolve()
    path = (root / name).resolve()
    trial.used = time.time()
    return path if path.is_relative_to(root) and path.is_file() else None


def start(job_id: str, owner: str) -> Optional[Dict[str, Any]]:
    """Start trying this run's change, ending the admin's earlier try. None for no such run."""
    job = admin_run._load(job_id, owner)
    if job is None:
        return None
    why = why_not({"id": job.id, "state": job.state})
    if why:
        raise admin_run.AdminRunConflict(why)
    with _LOCK:
        if sum(t.going() for o, t in _TRIES.items() if o != owner) >= MAX_TRIES:
            raise admin_run.AdminRunConflict(
                f"{MAX_TRIES} changes are being tried by other admins already. Try again when one ends.")
        if owner in _TRIES:
            _TRIES[owner].over.set()
        trial = _TRIES[owner] = Try(job=job.id, owner=owner, round=job.rounds, tree=job.tree)
    threading.Thread(target=_run, args=(trial, lambda dest: _rebuild(job, dest)),
                     name=f"admin-try-{job.id}", daemon=True).start()
    return view(job_id, owner)


def files_pass(job_id: str, owner: str) -> str:
    trial = _TRIES.get(owner)
    return trial.files_pass if trial is not None and trial.job == job_id and trial.going() else ""


def owner_by_pass(job_id: str, given: str) -> Optional[str]:
    """Whose try of this run ``given`` lets a browser read the files of, or None."""
    return next((owner for owner, trial in list(_TRIES.items()) if given and trial.job == job_id
                 and secrets.compare_digest(trial.files_pass.encode(), given.encode())), None)


def stop(job_id: str, owner: str) -> Optional[Dict[str, Any]]:
    trial = _TRIES.get(owner)
    if trial is not None and trial.job == job_id:
        trial.over.set()
        if trial.going():
            trial.state = "stopped"
    return view(job_id, owner)


# --- building and running it ---------------------------------------------------------------------

def _rebuild(job: admin_run.Job, dest: Path) -> List[str]:
    """The run's change on a fresh clone of its base, checked against the change that was graded.
    The files it touches. The clone's ``.git`` goes: its remote may be a URL with a login in it."""
    files = admin_run.rebuild(job, dest)
    shutil.rmtree(dest / ".git", ignore_errors=True)
    return files


def environment(places: Mapping[str, str], container: bool) -> Dict[str, str]:
    """What a try's agent starts with: this deployment's settings, less every secret and less what
    makes this process the deployment, then its own places (``tree``, ``run``, ``door``, ``exec``).

    A secret is one by its name, as for the gateway's services (``own_secrets``), and a value that
    holds one, or an address with a login in it, goes too."""
    from gateway import own_secrets

    secrets = [v for n, v in os.environ.items() if own_secrets._SECRET.search(n) and len(v.strip()) >= 8]
    env: Dict[str, str] = {}
    for name, value in os.environ.items():
        if own_secrets._SECRET.search(name) or _DEPLOYMENTS.match(name):
            continue
        if container and not _SETTINGS.match(name):
            continue
        if "\n" in value or _URL_WITH_LOGIN.search(value) or any(s in value for s in secrets):
            continue
        env[name] = value

    run, door = places["run"], places["door"]
    env.update({
        # A developer's own agent, on stores that start empty and go with the try.
        "AGENT_MODE": "local", "AGENT_DEV_USER": "admin", "AGENT_CHAT_API_KEY": "",
        "AGENT_FILE_STORAGE_ROOT": f"{run}/files", "UPLOAD_FOLDER": f"{run}/uploads",
        "AGENT_CODE_RUNS_DIR": f"{run}/code_runs", "AGENT_GENERATED_SKILLS_ROOT": f"{run}/skills",
        "AGENT_SKILL_PATHS": f"{run}/skills",
        "OVERPASS_CACHE_DIR": f"{run}/overpass", "QGIS_JOB_ROOT": f"{run}/qgis",
        "AGENT_CODE_EXEC_WORK_ROOT": places["exec"],
        "PYTHONPATH": places["tree"], "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1",
        # The door, by the addresses the boot gives it (admin_try_boot).
        "AGENT_MODEL_PROXY_URL": "{door}/model", "AGENT_PUBLIC_FETCH_SERVICE_URL": "{door}/fetch",
        "AGENT_WEB_SERVICE_URL": "{door}/web",
        "TRY_DOOR": f"{door}/door.sock", "TRY_AGENT_SOCKET": f"{run}/agent.sock",
        "TRY_SECONDS": str(LIFE_S),
    })
    if _search_node():
        env["OPENSEARCH_NODE"] = "{door}/search"
    for name in admin_door.RELAYED:
        where = urlsplit((os.getenv(name) or "").strip())
        if where.netloc:
            env[name] = f"{{door}}/to/{name}{where.path}"
    if (os.getenv("AGENT_RULES_FILE") or "").strip():
        env["AGENT_RULES_FILE"] = f"{run}/rules.json"
    if container:
        env.update({"HOME": f"{run}/home", "MPLCONFIGDIR": f"{run}/home", "TRY_NET": f"{door}/net.sock",
                    "HTTPS_PROXY": "{net}", "https_proxy": "{net}",
                    "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"})
    if container or (os.getenv(SERVICE_ENV) or "").strip():
        env[SERVICE_ENV] = "{door}/exec"
    return env


def _search_node() -> str:
    try:
        from agent_runtime.platform_endpoints import search_cluster

        return search_cluster()[0]
    except Exception:  # noqa: BLE001 - a tier that names no cluster: the try has no search either
        return ""


def container_argv(image: str, name: str, root: Path, env_file: Path, user: str, boot: str) -> List[str]:
    """``docker run`` for a try: the grade's container (no network, no capabilities, a read-only
    root) with the change read-only at /work and the try's own folders beside it."""
    return [
        "docker", "run", "--rm", "--init", "--name", name,
        "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--read-only", "--tmpfs", "/tmp:rw,size=1g,exec",
        "--pids-limit", os.getenv("AGENT_ADMIN_TEST_PIDS", "1024"),
        "--memory", os.getenv("AGENT_ADMIN_TEST_MEMORY", "6g"),
        "--cpus", os.getenv("AGENT_ADMIN_TEST_CPUS", "4"),
        "--env-file", str(env_file), "--user", user,
        "-v", f"{root / 'tree'}:/work:ro", "-v", f"{root / 'door'}:/door:ro", "-v", f"{root / 'run'}:/try:rw",
        # By the path the Docker host knows it by, since the code runs it asks for are mounted from there.
        "-v", f"{root / 'exec'}:{root / 'exec'}:rw",
        "--workdir", "/work", "--entrypoint", "python", image, "-c", boot,
    ]


def _launch(trial: Try) -> Tuple[Any, admin_door.Door]:
    """Start the try's agent and its door; the process (the docker CLI, for a container) and the door."""
    root = Path(trial.root or "")
    for name in ("door", "run/home", "exec"):
        (root / name).mkdir(parents=True)       # open to the container's user; ``root`` is this one's alone
    rules = Path((os.getenv("AGENT_RULES_FILE") or "").strip() or os.devnull)
    if rules.is_file():
        shutil.copyfile(rules, root / "run" / "rules.json")
    door = admin_door.Door(root / "door", trial.owner,
                           str((root / "exec").relative_to(admin_run._work_root().parent)))
    boot = Path(__file__).with_name("admin_try_boot.py").read_text(encoding="utf-8")
    image = (os.getenv(admin_gate.IMAGE_ENV) or "").strip()
    with open(root / "log.txt", "wb") as log:
        if image:
            env = environment({"tree": "/work", "run": "/try", "door": "/door", "exec": str(root / "exec")}, True)
            env_file = root / "env"
            env_file.write_text("".join(f"{n}={v}\n" for n, v in env.items()), encoding="utf-8")
            user = admin_gate.grading_user(root / "run")
            admin_gate.grading_user(root / "exec")
            trial.container = f"admin-try-{os.urandom(6).hex()}"
            argv = container_argv(image, trial.container, root, env_file, user, boot)
            return fork_safe.popen(argv, stdout=log, stderr=subprocess.STDOUT), door
        env = environment({n: str(root / n) for n in ("tree", "run", "door", "exec")}, False)
        return fork_safe.popen([sys.executable, "-c", boot], cwd=str(root / "tree"), env=env,
                               stdout=log, stderr=subprocess.STDOUT), door


def _client(trial: Try, read: Optional[float]) -> Any:
    """An HTTP client of the try's agent. Its folder is the changed code's to write, so the socket
    has to be one and not a link to another."""
    import httpx

    sock = trial.socket()
    if not stat.S_ISSOCK(os.lstat(sock).st_mode):
        raise FileNotFoundError(f"{sock.name} is not a socket")
    return httpx.Client(transport=httpx.HTTPTransport(uds=str(sock)), base_url="http://try",
                        timeout=httpx.Timeout(60.0, read=read), trust_env=False,
                        headers={"connection": "close"})


def _wait_until_ready(trial: Try, proc: Any) -> None:
    import httpx

    end = time.time() + START_S
    while not trial.over.wait(1):
        if proc.poll() is not None:
            raise admin_run.AdminRunError("the changed agent did not start")
        try:
            with _client(trial, 5) as client:
                if client.get("/health").status_code == 200:
                    return
        except (OSError, httpx.HTTPError):
            pass
        if time.time() > end:
            raise admin_run.AdminRunError(f"the changed agent did not answer within {START_S // 60} minutes")


def _switch_on(trial: Try, files: List[str]) -> None:
    """A plugin offered in the Market is off until a user installs it, and the one being tried is what
    the admin came to use. The agent refuses this for a plugin that is not offered that way."""
    parts = [f.split("/") for f in files if f.startswith(admin_gate.PACKAGES_DIR + "/")]
    with _client(trial, 30) as client:
        for plugin in sorted({p[3] for p in parts if len(p) > 4}):
            client.put(f"/agent/tool-installs/{plugin}", json={"installed": True})


def _own_run(trial: Try) -> None:
    """The run itself, in the try's store: what a changed Admin page has to show there (stage 349).
    It is the developer's own there, as everything in the try is."""
    there = Path(trial.root or "") / "run" / "files" / "admin_runs"
    there.mkdir(parents=True)
    record = {**(admin_run.get(trial.job, trial.owner) or {}), "owner": "local-admin"}
    (there / f"{trial.job}.json").write_text(json.dumps(record), encoding="utf-8")
    for kept in (admin_run._events_path(trial.job), admin_run._patch_path(trial.job), *admin_run.pictures(trial.job)):
        if kept.is_file():
            shutil.copyfile(kept, there / kept.name)


def _build_page(trial: Try) -> None:
    """Build the page while the agent starts. Without it the try is the deployed page on the changed
    agent, and says so."""
    root = Path(trial.root or "")
    try:
        with turn_control.bound(turn_control.TurnHandle(id=trial.job, owner=trial.owner, event=trial.over)):
            admin_frontend.build_page(root / "tree" / admin_frontend.FRONTEND, root)
        trial.page = "built"
    except BaseException as exc:  # noqa: BLE001 - a stop too: the try is over then
        trial.page, trial.page_log = "failed", str(exc)[-LOG_CHARS:]
    finally:
        shutil.rmtree(root / "page-source", ignore_errors=True)


def _run(trial: Try, build: Callable[[Path], List[str]]) -> None:
    """One try, from building it to clearing it away. Never raises: it ends in a state that says why."""
    proc = door = page = None
    try:
        _clear_leftovers()
        trial.root = Path(tempfile.mkdtemp(prefix="try-", dir=str(admin_run._work_root())))
        files = build(trial.root / "tree")
        if trial.over.is_set():
            return
        trial.state = "starting"
        if any(admin_frontend.builds(path) for path in files):
            trial.page = "building"
            _own_run(trial)
            page = threading.Thread(target=_build_page, args=(trial,), name=f"admin-try-page-{trial.job}", daemon=True)
            page.start()
        proc, door = _launch(trial)
        _wait_until_ready(trial, proc)
        if page is not None:
            page.join()
        if trial.over.is_set():
            return
        _switch_on(trial, files)
        trial.used = time.time()
        trial.state = "ready"
        while not trial.over.wait(2):
            now = time.time()
            if proc.poll() is not None:
                raise admin_run.AdminRunError("the changed agent stopped by itself")
            if now - trial.used > IDLE_S or now - trial.started > LIFE_S:
                trial.error = "It ended because nobody was using it."
                return
    except Exception as exc:  # noqa: BLE001 - a try ends in a recorded state, whatever happened
        logger.warning("trying admin run %s failed", trial.job, exc_info=True)
        trial.error = str(exc)[:2000] if isinstance(exc, admin_run.AdminRunError) \
            else f"{type(exc).__name__}: {exc}"[:2000]
        trial.state = "failed"
    finally:
        if trial.state != "failed":
            trial.state = "stopped"
        trial.over.set()
        if page is not None:
            page.join()
        _end(trial, proc, door)


def printed(trial: Try) -> str:
    """The last of what the try's agent printed, without its colours."""
    log = Path(trial.root or "") / "log.txt"
    if trial.log or not log.is_file():
        return trial.log
    return re.sub(r"\x1b\[[0-9;]*m", "", log.read_text(encoding="utf-8", errors="replace"))[-LOG_CHARS:]


def _end(trial: Try, proc: Any, door: Optional[admin_door.Door]) -> None:
    try:
        if proc is not None and proc.poll() is None:
            if trial.container:
                fork_safe.run(["docker", "kill", trial.container], capture_output=True, timeout=60)
            else:
                proc.terminate()
            try:
                proc.wait(10)
            except Exception:  # noqa: BLE001
                proc.kill()
        if door is not None:
            door.close()
        trial.log = printed(trial)
    except Exception:  # noqa: BLE001
        logger.warning("trying admin run %s: not everything was cleared away", trial.job, exc_info=True)
    finally:
        if trial.root is not None:
            shutil.rmtree(trial.root, ignore_errors=True)


def _clear_leftovers() -> None:
    """Remove the folders of tries whose process is gone: nobody answers at the door. The agents in
    them ended by themselves when it closed. A folder made just now may not have its door yet."""
    import socket

    for folder in admin_run._work_root().glob("try-*"):
        try:
            if time.time() - folder.stat().st_mtime < 600:
                continue
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(2)
                probe.connect(str(folder / "door" / "door.sock"))
        except OSError:
            shutil.rmtree(folder, ignore_errors=True)


# --- the page's requests, passed on --------------------------------------------------------------

_ASKED = frozenset({"accept", "accept-language", "content-type", "range"})
_ANSWERED = frozenset({"accept-ranges", "cache-control", "content-disposition", "content-encoding",
                       "content-length", "content-range", "content-type", "etag", "last-modified"})
#: What the changed code answers is shown by this origin, so a document of its own must not run here.
_HELD = (("Content-Security-Policy", "sandbox allow-downloads"), ("X-Content-Type-Options", "nosniff"),
         ("X-Accel-Buffering", "no"))

Answer = Tuple[int, List[Tuple[str, str]], Iterator[bytes]]


def relay(job_id: str, owner: str, method: str, path: str, query: str, headers: Mapping[str, str],
          body: bytes) -> Optional[Answer]:
    """One of the page's requests, answered by the changed agent. None when the admin has no try of
    this run that answers. Only the headers in ``_ASKED`` go through: the admin's sign-in and key are
    this deployment's, and nothing the changed code should see. A changed page may read the try's own
    admin mode, which has this one run (``_own_run``), and start nothing there."""
    trial = _TRIES.get(owner)
    parts = path.split("/")
    if trial is None or trial.job != job_id or trial.state != "ready" or parts[0] != "agent" or ".." in parts:
        return None
    if parts[1:2] == ["admin"] and (method != "GET" or trial.page != "built"):
        return None
    import httpx

    trial.used = time.time()
    try:
        client = _client(trial, None)
        answer = client.send(client.build_request(
            method, quote(f"/{path}") + (f"?{query}" if query else ""), content=body,
            headers={k: v for k, v in headers.items() if k.lower() in _ASKED}), stream=True)
    except (OSError, httpx.HTTPError) as exc:
        logger.info("trying admin run %s: the agent did not answer: %s", trial.job, type(exc).__name__)
        return None

    def chunks() -> Iterator[bytes]:
        try:
            for chunk in answer.iter_raw():
                trial.used = time.time()
                yield chunk
        except httpx.HTTPError:
            return                   # the try ended mid-answer; the page is told by its state
        finally:
            answer.close()
            client.close()

    return (answer.status_code,
            [(k, v) for k, v in answer.headers.multi_items() if k.lower() in _ANSWERED] + list(_HELD), chunks())


__all__ = ["container_argv", "environment", "files_pass", "no_place", "owner_by_pass", "page_file", "printed", "relay",
           "start", "stop", "view", "why_not"]
