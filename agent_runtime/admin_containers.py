"""The containers that the host starts beside users' code runs (architecture stage 353).

A grade's tests, the checks and the build of a changed page, the browser that opens a page, the agent
of a try, and each call of a QGIS tool (stage 370) run in a container of their own. The agent started
them itself, with its Docker socket. Behind the gateway it has none: the code execution service holds it
(``gateway/code_exec``), so there admin mode could grade nothing and try nothing, and create mode could
not open a draft's page.

This is the ``docker run`` of every one of them, built from a kind, the folders it is given and what
runs inside (``argv``). The agent starts it where it has Docker. With ``AGENT_CODE_EXEC_SERVICE_URL`` set
it asks the service, which checks the folders and builds it with this same function. So a request names
no image, no option of Docker's, and no folder but one of the host's own work (``WORK``).

None of them has a network, a capability or a root it can write, and each runs as the owner of the folder
it works in, never as root. A folder is mounted by its own path, never by a path inside one that a
container writes: Docker follows a link that it finds there.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import Any, BinaryIO, Dict, List, NamedTuple, Optional, Sequence, Tuple

import requests

from agent_runtime import code_execution, fork_safe, turn_control

logger = logging.getLogger(__name__)

#: Each kind, and the setting that names its image where the containers are started.
IMAGES = {"grade": "AGENT_ADMIN_TEST_IMAGE", "page": "AGENT_ADMIN_FRONTEND_IMAGE",
          "browser": "AGENT_VIEW_CHECK_IMAGE", "try": "AGENT_ADMIN_TEST_IMAGE", "qgis": "AGENT_QGIS_IMAGE"}
#: What a request may name for each kind: its folders, the one it works in first, and what runs inside.
ASKED: Dict[str, Tuple[Tuple[str, ...], Tuple[str, ...]]] = {
    "grade": (("tree",), ("args",)), "page": (("tree", "out"), ("command",)),
    "browser": (("there", "built", "run"), ()), "try": (("root",), ()), "qgis": (("job",), ("operation",))}
#: The folders of the work root that hold what these containers are given.
WORK = ("admin_runs", "view_checks", "qgis_jobs")
#: Which folder a container works in, on the container itself, so that one whose process has gone can be
#: found (stage 346).
LABEL = "iguide.admin.tree"
USER_ENV, DEFAULT_USER = "AGENT_ADMIN_TEST_USER", "1000:1000"
ROUTE = "/v1/host-containers"
#: How long the service may not answer before a container that it runs counts as lost. It ends one that
#: nobody has read for longer than this.
SILENT_S = 60.0

#: Inside the image that checks and builds the page.
APP, MODULES = "/opt/frontend/app", "/opt/frontend/node_modules"
#: Where the grade's global git configuration is, relative to the tree (stage 269): inside the grading
#: repository's own git directory, which the gate makes (``own_git``) and no change can write.
GATE_GITCONFIG = ".git/gate.gitconfig"


class NoContainer(Exception):
    """A container could not be started, or was lost. That says nothing about what it was to run."""


def work_folder(name: str) -> Path:
    """One of the ``WORK`` folders: by a path that is the same where the containers are started."""
    folder = Path(os.getenv(code_execution.WORK_ROOT_ENV) or "/tmp/iguide_codeexec") / name
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# --- the docker run of each ----------------------------------------------------------------------

class _Made(NamedTuple):
    works_in: Optional[Path]
    owned: Optional[Path]              # whose owner it runs as
    options: List[str]
    command: List[str]


#: What a grade is given of the processors while something else wants them, where a container that names
#: nothing has 1024: it runs in many parts at once (stage 356), beside the turns of whoever uses the agent.
GIVES_WAY = ["--cpu-shares", "64"]


def _limits(memory: str, pids: str) -> List[str]:
    return ["--pids-limit", pids, "--memory", os.getenv("AGENT_ADMIN_TEST_MEMORY") or memory,
            "--cpus", os.getenv("AGENT_ADMIN_TEST_CPUS") or "4"]


def _env(**values: str) -> List[str]:
    return [part for name, value in values.items() for part in ("--env", f"{name}={value}")]


def _grade(tree: Path, args: Sequence[str]) -> _Made:
    """A grade's Python, with the agent's own image (its interpreter and packages) and the tree as /work.
    The change's code runs when the tests import it; here it can reach nothing (stage 170)."""
    return _Made(tree, tree, [
        "--tmpfs", "/tmp:rw,size=1g,exec", *_limits("6g", os.getenv("AGENT_ADMIN_TEST_PIDS") or "1024"), *GIVES_WAY,
        # The lowest-precedence identity git has: a test's own -c, environment or repository
        # configuration outranks it (stage 269; stage 267's environment variables outranked them).
        *_env(HOME="/tmp", MPLCONFIGDIR="/tmp", PYTHONPATH="/work", PYTHONDONTWRITEBYTECODE="1",
              GIT_CONFIG_GLOBAL=f"/work/{GATE_GITCONFIG}"),
        "-v", f"{tree}:/work:rw", "--workdir", "/work"], ["python", *args])


def _page(command: str, tree: Optional[Path] = None, out: Optional[Path] = None) -> _Made:
    """A check of the page, or its build: the tree is read-only, its ``node_modules`` a scratch mount for
    esbuild's output, and ``out`` the one folder it may write."""
    options = ["--tmpfs", "/tmp:rw,size=512m,exec", *_limits("4g", "512"), *GIVES_WAY, *_env(HOME="/tmp")]
    if tree:
        options += ["--tmpfs", f"{APP}/node_modules:rw,size=512m,exec,mode=1777", "-v", f"{tree}:{APP}:ro", "--workdir", APP]
    if out:
        options += ["-v", f"{out}:/page:rw", *_env(PAGE_OUT="/page")]
    return _Made(tree, out or tree, options, ["sh", "-c", f"PATH={MODULES}/.bin:$PATH; {command}"])


def _browser(there: Path, built: Optional[Path] = None, run: Optional[Path] = None) -> _Made:
    """A look at a page: ``there`` holds what to do, ``built`` the page, and ``run`` the socket of the agent
    behind it, which only its owner may write to."""
    return _Made(there, run or there, [
        "--tmpfs", "/tmp:rw,size=1g", "--pids-limit", "512", "--memory", "2g", *_env(HOME="/tmp"),
        *(part for folder, inside in ((there, "/look"), (built, "/page"), (run, "/agent")) if folder
          for part in ("-v", f"{folder}:{inside}:ro"))], ["python", "/look/run.py", "/look/spec.json"])


def _try(root: Path) -> _Made:
    """The agent of a try: the change read-only, and the try's own folders beside it."""
    boot = Path(__file__).with_name("admin_try_boot.py").read_text(encoding="utf-8")
    return _Made(root, root / "run", [
        "--tmpfs", "/tmp:rw,size=1g,exec", *_limits("6g", os.getenv("AGENT_ADMIN_TEST_PIDS") or "1024"),
        "--env-file", str(root / "env"),
        "-v", f"{root / 'tree'}:/work:ro", "-v", f"{root / 'door'}:/door:ro", "-v", f"{root / 'run'}:/try:rw",
        # By the path the Docker host knows it by, since the code runs it asks for are mounted from there.
        "-v", f"{root / 'exec'}:{root / 'exec'}:rw", "--workdir", "/work"], ["python", "-c", boot])


#: What QGIS runs, from ``job``/spec.json. Sent as text, so that the image needs nothing but QGIS.
QGIS_WORKER = Path(__file__).resolve().parent.parent / "rag_pipeline" / "qgis_pyqgis_worker.py"


def _qgis(job: Path, operation: str) -> _Made:
    """One call of a QGIS tool (``rag_pipeline/qgis_job.py``): its own folder and nothing else, by the path
    the host knows it by, since QGIS is told that path and names it again in what it says. It may use as much
    as a run of the user's code."""
    return _Made(job, job, [
        "--tmpfs", "/tmp:rw,size=1g", "--pids-limit", "512", "--memory", code_execution.DEFAULT_MEMORY,
        "--cpus", code_execution.DEFAULT_CPUS, *_env(HOME="/tmp", TMPDIR=f"{job}/tmp", QT_QPA_PLATFORM="offscreen"),
        "-v", f"{job}:{job}:rw", "--workdir", f"{job}/out"],
        # Debian's Python: QGIS's modules are built for it, not for the one that the agent runs on.
        ["/usr/bin/python3", "-c", QGIS_WORKER.read_text(encoding="utf-8"), str(operation), f"{job}/spec.json"])


_KINDS = {"grade": _grade, "page": _page, "browser": _browser, "try": _try, "qgis": _qgis}


def _user(folder: Optional[Path]) -> str:
    """The owner of ``folder``, so that what one side writes is the other's to read; never root."""
    owner = folder.stat() if folder else None
    user = f"{owner.st_uid}:{owner.st_gid}" if owner and owner.st_uid else (os.getenv(USER_ENV) or DEFAULT_USER).strip()
    if int(user.partition(":")[0]) == 0:
        raise ValueError(f"{USER_ENV} must not be root")
    return user


def argv(kind: str, name: str, **given: Any) -> List[str]:
    """``docker run`` for one container of ``kind``, from what ``ASKED`` names for it."""
    made = _KINDS[kind](**given)
    program, *args = made.command
    return [
        "docker", "run", "--rm", "--init", "--name", name, *(["--label", f"{LABEL}={made.works_in}"] if made.works_in else []),
        "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
        "--user", _user(made.owned), *made.options, "--entrypoint", program, image(kind), *args]


_OWN: Dict[str, Tuple[float, str]] = {}


def _own_image() -> str:
    """The image of the container that this process runs in, or ``""`` where it runs in none."""
    name = socket.gethostname()
    at, own = _OWN.get(name, (0.0, ""))
    # Docker names a container's host after its id. Another name could be some other container's.
    if own or (at and time.monotonic() - at < 30) or not re.fullmatch(r"[0-9a-f]{12}", name) or not shutil.which("docker"):
        return own
    with suppress(OSError, subprocess.SubprocessError):
        seen = fork_safe.run(["docker", "inspect", "--type", "container", "--format", "{{.Image}}", name],
                             capture_output=True, text=True, timeout=10)
        own = seen.stdout.strip() if seen.returncode == 0 else ""
    _OWN[name] = (time.monotonic(), own)
    return own


def image(kind: str) -> str:
    """The image that a container of ``kind`` starts from here, or ``""``. QGIS is part of the agent's own
    image, which the code execution service runs from too, so where no other is named for it, it is that one."""
    named = (os.getenv(IMAGES[kind]) or "").strip()
    return (named if named != "local" else "") or (_own_image() if kind == "qgis" else "")


# --- starting and ending them --------------------------------------------------------------------

def _service() -> Optional[code_execution._ServiceClient]:
    url = (os.getenv(code_execution.SERVICE_ENV) or "").strip()
    return code_execution._ServiceClient(url) if url else None


def missing(kind: str) -> str:
    """Why this process cannot start a container of ``kind``, or ``""``."""
    if not image(kind):
        return f"{IMAGES[kind]} names no image"
    return "" if shutil.which("docker") else "Docker is not available"


_SAID: Dict[str, Tuple[float, Dict[str, str]]] = {}
OLDER = "its version is older than this agent's"


def why_not(kind: str) -> str:
    """Why no container of ``kind`` can be started for this agent, or ``""``. A service that does not answer
    now may when it is needed, so that is no reason."""
    service = _service()
    if service is None:
        why = missing(kind)
        return f"{why} where the agent runs." if why else ""
    at, said = _SAID.get(service.url, (0.0, {}))
    if not at or time.monotonic() - at > 30:
        try:
            said = service.call("GET", ROUTE, timeout=3).get("missing") or {}
        except requests.RequestException:
            said = {}
        except RuntimeError as exc:                # it answers, and refuses the question or does not know it
            said = dict.fromkeys(IMAGES, OLDER if str(exc).endswith("404") else str(exc))
        _SAID[service.url] = (time.monotonic(), said)
    # One that names the others and not this one was built before there was this one.
    why = said.get(kind, OLDER if said else "")
    return f"The code execution service starts the containers here, and cannot start this one: {why}." if why else ""


class _Remote(code_execution._RemoteRun):
    """A container that the code execution service runs. It is read for up to half an hour, so a request that
    fails is not yet the end of it."""
    START = ROUTE
    EVERY_S = 1.0                                  # each look is a request
    _silent = 0.0

    def __init__(self, client: Any, spec: Dict[str, Any], stdout: BinaryIO, stderr: BinaryIO) -> None:
        # Its own copies of the two files, as a process has: whoever starts it may close theirs.
        super().__init__(client, spec, stdout=os.fdopen(os.dup(stdout.fileno()), "ab"),
                         stderr=os.fdopen(os.dup(stderr.fileno()), "ab"))

    def _poll(self) -> None:
        try:
            super()._poll()
            self._silent = 0.0
        except requests.RequestException as exc:
            self._silent = self._silent or time.monotonic()
            if time.monotonic() - self._silent > SILENT_S:
                raise NoContainer("the code execution service does not answer") from exc
        except RuntimeError as exc:                # it was started again, and knows nothing of this one
            raise NoContainer(f"the container was lost ({exc})") from exc


def start(kind: str, stdout: BinaryIO, stderr: BinaryIO, **given: Any) -> Any:
    """Start one container. What it prints goes to the two files, and what is returned has ``poll``, ``wait``,
    ``kill`` and ``returncode``, as a process has. ``end`` ends it."""
    service = _service()
    if service is None:
        try:
            return fork_safe.popen(argv(kind, f"iguide-{kind}-{os.urandom(6).hex()}", **given), stdout=stdout, stderr=stderr)
        except OSError as exc:
            raise NoContainer(f"Docker could not be started: {exc}") from exc
    asked = {"kind": kind, **{k: str(v) if isinstance(v, Path) else v for k, v in given.items() if v is not None}}
    until = time.monotonic() + SILENT_S
    while True:
        try:
            return _Remote(service, asked, stdout, stderr)
        except requests.RequestException as exc:
            if time.monotonic() > until:
                raise NoContainer("the code execution service does not answer") from exc
        except RuntimeError as exc:
            raise NoContainer(str(exc)) from exc
        turn_control.raise_if_cancelled()
        time.sleep(1)


def run(kind: str, timeout: float, **given: Any) -> Tuple[int, str, str]:
    """``(returncode, stdout, stderr)`` of one container. It ends with the run it belongs to (stage 346): Stop
    raises ``TurnCancelled``, and ``timeout`` raises ``TimeoutExpired``."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        box = start(kind, out, err, **given)
        deadline = time.monotonic() + timeout
        try:
            while box.poll() is None:
                turn_control.raise_if_cancelled()
                if time.monotonic() > deadline:
                    raise subprocess.TimeoutExpired(f"docker run ({kind})", timeout)
                time.sleep(getattr(box, "EVERY_S", turn_control.POLL_S))
        except BaseException:
            with suppress(Exception):              # Docker's CLI, or the container itself when the service has it
                box.kill()
                box.wait(10)
            if given.get(ASKED[kind][0][0]):
                end(given[ASKED[kind][0][0]])
            raise
        out.seek(0)
        err.seek(0)
        said, complained = (f.read().decode("utf-8", "replace") for f in (out, err))
    if box.returncode == 125:                      # Docker's own word for a container that it did not run
        raise NoContainer(f"Docker could not start it: {complained.strip()[-300:]}")
    return box.returncode, said, complained


def end_here(folder: Path) -> None:
    """``end``, where the containers are started."""
    seen = fork_safe.run(["docker", "ps", "--filter", f"label={LABEL}", "--format", '{{.ID}} {{.Label "%s"}}' % LABEL],
                         capture_output=True, text=True, timeout=30)
    for line in (seen.stdout or "").splitlines():
        container, _, works_in = line.partition(" ")
        if works_in == str(folder) or works_in.startswith(f"{folder}/"):
            fork_safe.run(["docker", "kill", container], capture_output=True, timeout=30)


def end(folder: Path) -> None:
    """End the containers at work in ``folder`` or under it. Docker runs them, so one outlives the process that
    asked for it."""
    try:
        service = _service()
        if service is not None:
            service.call("POST", f"{ROUTE}/end", json_body={"folder": str(folder)}, timeout=90)
        elif shutil.which("docker"):
            end_here(folder)
    except Exception:  # noqa: BLE001 - it ends by itself, later
        logger.warning("the containers under %s could not be ended", folder, exc_info=True)


__all__ = ["APP", "ASKED", "GATE_GITCONFIG", "IMAGES", "LABEL", "MODULES", "NoContainer", "ROUTE", "USER_ENV", "WORK", "argv",
           "end", "end_here", "image", "missing", "run", "start", "why_not", "work_folder"]
