"""The code execution service (gateway G2): the only holder of the Docker socket.

The agent keeps everything ``CodeExecutor.execute`` does around a run (the workspace, staging, the
tool bridge, artifacts, the run record) and asks this service for the two things that need Docker:
an install phase and a run phase. ``agent_runtime.code_execution.ServiceCodeExecutor`` is the
client, selected by ``AGENT_CODE_EXEC_SERVICE_URL``; ``execute``'s arguments and result are the
same either way.

**The service builds every ``docker run`` itself.** A request names paths and switches, never an
argument vector, and each path must be inside ``AGENT_CODE_EXEC_WORK_ROOT`` and of the shape the
executor creates (``agentexec_*`` run dirs, a workspace's ``.deps``, a run's ``_bridge``). The image,
memory, CPU and network posture are the service's settings. So a caller that can reach this
service can start a sandboxed run over its own work dir, and nothing more: no host path, no
privileged flag, no other image. The work root is shared with the agent at the same path, as it is
today between agent-api and the host's Docker. A container runs as the user who owns the directory it
mounts, which is the agent's, not as this process, which is root for the Docker socket (stage 342).

Routes::

    POST /v1/install           {work, deps, deps_cache?, constraints?, turn?} -> the finished phase
    POST /v1/runs              {work, deps_cache?, entrypoint?, bridge_dir?, runtime?, turn?} -> {id}
    GET  /v1/runs/<id>?out=&err=  new output since those byte offsets, and whether it has ended
    POST /v1/runs/<id>/signal  {"signal": "USR1" | "KILL"}   (a stack sample, or a kill)
    GET  /v1/runs/<id>/egress  the run's network record (gateway/egress/log.py), once it ended
    DELETE /v1/runs/<id>
    POST /v1/probe             what the image ships, {name: version} or null
    POST /v1/kernels           {workspace, cwd?, deps_cache?, turn?} -> {id}   a live notebook
                               kernel (stage 210), its protocol relayed over the container's stdio
    POST /v1/kernels/<id>/send {lines: [...]}   kernel messages, one JSON object per line
    GET  /v1/kernels/<id>/recv?wait=   lines since the last recv, waiting up to 25 s for one
    DELETE /v1/kernels/<id>
    GET  /v1/host-containers   which of the host's own containers cannot be started here, and why
    POST /v1/host-containers   {kind, its folders, what runs inside} -> {id}   one of them
                               (``agent_runtime/admin_containers.py``), read and ended as a run is
    POST /v1/host-containers/end {folder}   end those at work under this folder
    GET  /health

``AGENT_CODE_EXEC_SERVICE_TOKEN``, when set, is required on every route but ``/health``.
Run it: ``python -m gateway.code_exec`` (loopback, port 5057).
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Dict, List, Optional

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from agent_runtime import admin_containers, fork_safe
from agent_runtime import code_execution as ce

logger = logging.getLogger("gateway.code_exec")

DEFAULT_PORT = 5057
TOKEN_ENV = "AGENT_CODE_EXEC_SERVICE_TOKEN"
#: A folder under the work root, relative to it, that this request's paths must be in (stage 345):
#: what an admin's change asks for while it is being tried comes through a door that sets it. It
#: takes paths away and adds none.
ROOT_HEADER = "x-iguide-exec-root"
_held_to: ContextVar[str] = ContextVar("code_exec_root", default="")
#: What such a container runs before anything else (stage 354): it looks for the mark that
#: ``_only_checked`` left in each of its folders, and ends where one has none.
_MARK = f".iguide_checked_{uuid.uuid4().hex}"
_LOOK = f"""import os, sys
for place in sys.argv[1].split(","):
    mark = os.path.join(place, {_MARK!r})
    if not os.path.isfile(mark):
        sys.exit(f"{{place}} is not the folder that was checked")
    if os.access(place, os.W_OK):
        os.unlink(mark)
os.execvp(sys.argv[2], sys.argv[2:])"""
_KEEP_ENDED_S = 600
#: The agent reads a run several times a second. One nobody has read for this long was started by an
#: agent that is gone, and the time limit on a run is the agent's to keep.
_LOST_S = 120
_MIND_S = 10

_lock = threading.Lock()
_runs: Dict[str, Dict[str, Any]] = {}
_minder: Optional[threading.Thread] = None
_executor: Optional[ce.DockerCodeExecutor] = None


class Refused(ValueError):
    pass


def executor() -> ce.DockerCodeExecutor:
    global _executor
    if _executor is None:
        _executor = ce.DockerCodeExecutor()
    return _executor


def _root() -> Path:
    raw = (os.getenv(ce.WORK_ROOT_ENV) or "").strip()
    if not raw:
        raise Refused(f"the service needs {ce.WORK_ROOT_ENV}: runs mount only paths under it")
    root = Path(raw).resolve()
    held_to = (root / _held_to.get()).resolve()
    if held_to != root and root not in held_to.parents:
        raise Refused(f"{ROOT_HEADER} is not a folder under the work root")
    return held_to


def _inside(value: Any, what: str, pattern: str) -> Path:
    """A path the request named, resolved, inside the work root and of the expected shape."""
    if not isinstance(value, str) or not value:
        raise Refused(f"{what} is required")
    path = Path(value).resolve()
    root = _root()
    if root not in path.parents:
        raise Refused(f"{what} is not under the work root")
    if not re.fullmatch(pattern, str(path.relative_to(root))):
        raise Refused(f"{what} is not a path the executor creates")
    if not path.is_dir():
        raise Refused(f"{what} does not exist")
    return path


def _work(spec: Dict[str, Any]) -> Path:
    return _inside(spec.get("work"), "work", r"agentexec_[A-Za-z0-9_]+")


def _optional(spec: Dict[str, Any], key: str, pattern: str) -> Optional[Path]:
    return _inside(spec[key], key, pattern) if spec.get(key) else None


def _deps_cache(spec: Dict[str, Any]) -> Optional[Path]:
    return _optional(spec, "deps_cache", r"agentws_[A-Za-z0-9_.-]+/" + re.escape(ce.DEPS_DIRNAME))


def _as_owner(argv: List[str], mounted: Path) -> List[str]:
    """``argv`` with its container run as the owner of the directory it works in.

    The executor names this process's user. That is root here, and root with every capability
    dropped cannot write what another user owns: a run could change no file an earlier step or the
    agent had left, pip could not write its folders, and a notebook's kernel could write nothing.
    The owner is read from the disk, not from the request."""
    owner = mounted.stat()
    argv[argv.index("--user") + 1] = f"{owner.st_uid}:{owner.st_gid}"
    return _only_checked(argv) if _held_to.get() else argv


def _only_checked(argv: List[str]) -> List[str]:
    """``argv`` for a change that is being tried: it runs only in the folders that were checked.

    That change's agent has these folders itself, unlike any other caller's, and could put another in
    the place of one after ``_inside`` looked and before Docker mounts it. So each is marked, by
    descriptor, and the container looks for the mark (``_LOOK``). ``-I``: nothing of a folder's is
    imported before that."""
    root, places = _root(), []
    for flag, value in zip(argv, argv[1:]):
        folder, _, inside = value.partition(":")
        if flag == "-v" and root in Path(folder).parents:
            os.close(ce._open_in(root, Path(folder).relative_to(root) / _MARK, os.O_WRONLY | os.O_CREAT))
            places.append(inside.rpartition(":")[0])
    at = argv.index(executor().image) + 1
    return [*argv[:at], "python", "-I", "-c", _LOOK, ",".join(places), *argv[at:]]


def _turn(spec: Dict[str, Any]) -> Optional[str]:
    turn = spec.get("turn")
    return turn if isinstance(turn, str) and re.fullmatch(r"[A-Za-z0-9-]{1,64}", turn) else None


def _profile(spec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The run's user profile (per-user egress), as the agent read it from its turn's user.

    Until G3 hands the service the principal itself, this is the agent's word. It cannot widen
    past the deployment: the level is capped at the service's own ceiling, the blocklist still
    wins, and every address must still be public."""
    raw = spec.get("egress_profile")
    if raw is None:
        return {"level": "off", "hosts": [], "plugin_run": True} if spec.get("plugin_run") is True else None
    from gateway.egress import policy

    clean = policy.clean_profile(raw)
    if clean is None:
        raise Refused("egress_profile must be {level, hosts} with at most 20 host names")
    # A user's tool plugin (stage 254): ``egress_args`` keeps the run offline unless this profile
    # grants a host and runs carry per-user profiles. It can only narrow.
    return {**clean, "plugin_run": True} if spec.get("plugin_run") is True else clean


def _token_ok(request: Request) -> bool:
    want = (os.getenv(TOKEN_ENV) or "").strip()
    if not want:
        return True
    got = request.headers.get("x-iguide-exec-token") or ""
    return hmac.compare_digest(want.encode(), got.encode())


def _refuse(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _guarded(handler):
    async def wrapped(request: Request):
        if not _token_ok(request):
            return _refuse(401, "the code execution service did not accept this caller")
        try:
            raw = await request.body() if request.method == "POST" else b""
            body = json.loads(raw) if raw.strip() else {}
        except ValueError:
            return _refuse(400, "the body is not JSON")
        held = _held_to.set(request.headers.get(ROOT_HEADER) or "")
        try:
            from starlette.concurrency import run_in_threadpool

            return await run_in_threadpool(handler, request, body if isinstance(body, dict) else {})
        except Refused as exc:
            return _refuse(400, str(exc))
        finally:
            _held_to.reset(held)
    return wrapped


def install(request: Request, spec: Dict[str, Any]) -> JSONResponse:
    work = _work(spec)
    deps = spec.get("deps")
    if not isinstance(deps, list) or not deps:
        raise Refused("deps must be a non-empty list")
    kept, rejected = ce._sanitize_deps(deps)
    if rejected or len(kept) != len(deps):
        raise Refused(f"unsafe dependencies refused: {rejected}")
    constraints = spec.get("constraints")
    if constraints is not None and not (isinstance(constraints, str)
                                        and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}\.txt", constraints)):
        raise Refused("constraints is a file name under the run's pip directory")
    name = f"agentexec_pip_{uuid.uuid4().hex[:12]}"
    argv = _as_owner(executor().build_install_argv(
        work, kept, name, _deps_cache(spec), constraints, turn=_turn(spec),
        egress_profile=_profile(spec)), work)
    try:
        proc = fork_safe.run(argv, capture_output=True, text=True,
                             timeout=ce.DEFAULT_INSTALL_TIMEOUT + 5)
    except subprocess.TimeoutExpired as exc:
        fork_safe.run(["docker", "kill", name], capture_output=True)
        out, err = ce._timed_out_output(exc)
        return JSONResponse({"name": name, "returncode": None, "stdout": out, "stderr": err,
                             "timed_out": True})
    return JSONResponse({"name": name, "returncode": proc.returncode, "stdout": proc.stdout,
                         "stderr": proc.stderr, "timed_out": False})


def start_run(request: Request, spec: Dict[str, Any]) -> JSONResponse:
    work = _work(spec)
    entrypoint = spec.get("entrypoint")
    if entrypoint is not None:
        if not (isinstance(entrypoint, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,200}",
                                                             entrypoint)
                and ".." not in entrypoint.split("/")):
            raise Refused("entrypoint is a relative path inside the work dir")
    bridge = _optional(spec, "bridge_dir", r"agentexec_[A-Za-z0-9_]+_bridge")
    name = f"agentexec_{uuid.uuid4().hex[:12]}"
    argv = _as_owner(executor().build_argv(work, name, _deps_cache(spec), entrypoint,
                                           **({"bridge_dir": bridge} if bridge else {}),
                                           **({"runtime": True} if spec.get("runtime") else {}),
                                           turn=_turn(spec), egress_profile=_profile(spec)), work)
    started = _keep(name, argv, work)
    # The service's own record that this turn ran code (G3c: gateway/checks.py reads it).
    from gateway.code_exec import records

    records.note(_turn(spec), name)
    return started


def _keep(name: str, argv: List[str], work: Path) -> JSONResponse:
    """Start a container and hold it for whoever asked, who reads it by its id. ``work`` is the folder
    that it is of no use without."""
    out = tempfile.NamedTemporaryFile(prefix=f"{name}_out_", delete=False)
    err = tempfile.NamedTemporaryFile(prefix=f"{name}_err_", delete=False)
    proc = fork_safe.popen(argv, stdout=out, stderr=err)
    with _lock:
        _sweep()
        _runs[name] = {"proc": proc, "out": out.name, "err": err.name, "ended": None,
                       "read": time.monotonic(), "work": work}
    out.close()
    err.close()
    _keep_minding()
    return JSONResponse({"id": name})


def _mind() -> None:
    """Stop what no agent will come back for: a run nobody reads any more, a kernel past its idle
    limit, and either once its directory is gone (a try's, when the try ended: stage 345)."""
    now = time.monotonic()
    with _lock:
        for run in _runs.values():
            if run["ended"] is None and run["proc"].poll() is not None:
                run["ended"] = now
        _sweep()
        lost = [name for name, run in _runs.items() if run["ended"] is None
                and (now - run["read"] > _LOST_S or not run["work"].is_dir())]
    for name in lost:
        logger.warning("stopping %s: the agent that started it is gone", name)
        fork_safe.run(["docker", "kill", name], capture_output=True, timeout=30)
    _sweep_kernels()


def _keep_minding() -> None:
    """The thread that does so, from the first container on."""
    global _minder

    def loop() -> None:
        while True:
            time.sleep(_MIND_S)
            try:
                _mind()
            except Exception:  # noqa: BLE001 - the next look may work
                logger.warning("could not look for abandoned runs", exc_info=True)

    with _lock:
        if _minder is None:
            _minder = threading.Thread(target=loop, name="code-exec-minder", daemon=True)
            _minder.start()


def _sweep() -> None:
    now = time.monotonic()
    for key in [k for k, r in _runs.items() if r["ended"] and now - r["ended"] > _KEEP_ENDED_S]:
        _forget(key)


def _forget(name: str) -> None:
    run = _runs.pop(name, None)
    if run:
        for f in (run["out"], run["err"]):
            try:
                os.unlink(f)
            except OSError:
                pass


def _run(name: str) -> Dict[str, Any]:
    with _lock:
        run = _runs.get(name)
    if run is None:
        raise Refused(f"no run {name}")
    return run


def _read_from(path: str, offset: int) -> bytes:
    try:
        with open(path, "rb") as fh:
            fh.seek(max(0, offset))
            return fh.read(4 * 1024 * 1024)
    except OSError:
        return b""


def poll_run(request: Request, spec: Dict[str, Any]) -> JSONResponse:
    name = request.path_params["id"]
    run = _run(name)
    run["read"] = time.monotonic()
    rc = run["proc"].poll()
    if rc is not None and run["ended"] is None:
        run["ended"] = time.monotonic()
    try:
        oo, eo = int(request.query_params.get("out") or 0), int(request.query_params.get("err") or 0)
    except ValueError:
        raise Refused("out and err are byte offsets")
    out, err = _read_from(run["out"], oo), _read_from(run["err"], eo)
    done = rc is not None and len(out) < 4 * 1024 * 1024 and len(err) < 4 * 1024 * 1024
    return JSONResponse({"done": done, "returncode": rc if done else None,
                         "out": out.decode("utf-8", "replace"), "out_bytes": len(out),
                         "err": err.decode("utf-8", "replace"), "err_bytes": len(err)})


def signal_run(request: Request, spec: Dict[str, Any]) -> JSONResponse:
    name = request.path_params["id"]
    _run(name)
    sig = spec.get("signal")
    if sig == "USR1":
        argv = ["docker", "kill", "--signal", "USR1", name]
    elif sig == "KILL":
        argv = ["docker", "kill", name]
    else:
        raise Refused("signal is USR1 (a stack sample) or KILL")
    proc = fork_safe.run(argv, capture_output=True, text=True, timeout=30)
    return JSONResponse({"returncode": proc.returncode})


def egress_of(request: Request, spec: Dict[str, Any]) -> JSONResponse:
    names = [n for n in (request.query_params.get("names") or "").split(",")
             if re.fullmatch(r"agentexec_(pip_)?[0-9a-f]{12}", n)]
    return JSONResponse({"note": ce.egress_note(*names)})


def delete_run(request: Request, spec: Dict[str, Any]) -> JSONResponse:
    with _lock:
        _forget(request.path_params["id"])
    return JSONResponse({"ok": True})


def probe(request: Request, spec: Dict[str, Any]) -> JSONResponse:
    return JSONResponse({"versions": executor()._probe_versions()})


# --- live notebook kernels (stage 210) ---------------------------------------------------------
#
# The service holds the container, as it holds a run's; the agent sends and receives the kernel's
# lines over HTTP (agent_runtime/live_kernels.ServiceChannel). The container is built here from
# paths, as a run's is: the kernel's own copy of the conversation's folder, which the agent keeps
# (``agentws_kernel_*``, stage 360), and the conversation's dependency cache.

_kernels: Dict[str, Dict[str, Any]] = {}
_KERNEL_LINES = 100
_KERNEL_LINE_BYTES = 8 * 1024 * 1024


def _kernel_cwd(value: Any) -> str:
    if value in (None, ""):
        return ""
    if not (isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_. /-]{0,200}", value)
            and ".." not in value.split("/")):
        raise Refused("cwd is a relative directory inside the workspace")
    return value.strip("/")


def _sweep_kernels() -> None:
    """A kernel nobody has read from for the agent's idle limit and ten minutes more belongs to an
    agent that is gone, and one whose workspace was removed has nothing left to work on."""
    from agent_runtime import live_kernels

    limit = live_kernels.idle_seconds() + 600
    now = time.monotonic()
    with _lock:
        stale = [k for k, v in _kernels.items() if now - v["last"] > limit or not v["proc"].alive()
                 or not v["workspace"].is_dir()]
    for key in stale:
        with _lock:
            kernel = _kernels.pop(key, None)
        if kernel:
            kernel["proc"].close()


def _kernel(name: str) -> Dict[str, Any]:
    with _lock:
        kernel = _kernels.get(name)
    if kernel is None:
        raise Refused(f"no kernel {name}")
    kernel["last"] = time.monotonic()
    return kernel


def start_kernel(request: Request, spec: Dict[str, Any]) -> JSONResponse:
    from agent_runtime import live_kernels

    workspace = _inside(spec.get("workspace"), "workspace", r"agentws_[A-Za-z0-9_.-]+")
    cwd = _kernel_cwd(spec.get("cwd"))
    if cwd and not (workspace / cwd).resolve().is_dir():
        raise Refused("cwd does not exist in the workspace")
    _sweep_kernels()
    name = f"agentkernel_{uuid.uuid4().hex[:12]}"
    argv = _as_owner(executor().build_kernel_argv(
        workspace, name, live_kernels.bridge_source(), cwd, _deps_cache(spec), turn=_turn(spec),
        egress_profile=_profile(spec)), workspace)
    from gateway.code_exec import records

    records.note(_turn(spec), name)
    proc = live_kernels.PipeProcess(argv, container=name)
    with _lock:
        _kernels[name] = {"proc": proc, "last": time.monotonic(), "workspace": workspace}
    _keep_minding()
    return JSONResponse({"id": name})


def send_kernel(request: Request, spec: Dict[str, Any]) -> JSONResponse:
    kernel = _kernel(request.path_params["id"])
    lines = spec.get("lines")
    if not (isinstance(lines, list) and 0 < len(lines) <= _KERNEL_LINES
            and all(isinstance(x, str) and len(x) <= _KERNEL_LINE_BYTES and "\n" not in x for x in lines)):
        raise Refused(f"lines is a list of 1 to {_KERNEL_LINES} single-line strings")
    try:
        for line in lines:
            kernel["proc"].send_line(line)
    except ConnectionError as exc:
        raise Refused(str(exc)) from None
    return JSONResponse({"ok": True})


def recv_kernel(request: Request, spec: Dict[str, Any]) -> JSONResponse:
    kernel = _kernel(request.path_params["id"])
    try:
        wait = min(25.0, max(0.0, float(request.query_params.get("wait") or 0)))
    except ValueError:
        raise Refused("wait is a number of seconds")
    lines, ended = kernel["proc"].read_lines(wait)
    return JSONResponse({"lines": lines, "ended": ended,
                         **({"stderr": kernel["proc"].stderr_tail()} if ended else {})})


def delete_kernel(request: Request, spec: Dict[str, Any]) -> JSONResponse:
    with _lock:
        kernel = _kernels.pop(request.path_params["id"], None)
    if kernel:
        kernel["proc"].close()
    return JSONResponse({"ok": True})


# --- the containers the host starts beside users' code (stage 353) ------------------------------
#
# Admin mode's (a grade, a page's checks, a browser, a try) and the browser for a draft's page. Built
# from a kind and folders by ``agent_runtime/admin_containers.py``, and read, ended and swept as a
# run is.

def _hosts_only() -> None:
    if _held_to.get():
        raise Refused("a change that is being tried has none of the host's own containers")


def host_containers(request: Request, spec: Dict[str, Any]) -> JSONResponse:
    _hosts_only()
    return JSONResponse({"missing": {kind: admin_containers.missing(kind) for kind in admin_containers.IMAGES}})


def start_host_container(request: Request, spec: Dict[str, Any]) -> JSONResponse:
    _hosts_only()
    kind = spec.get("kind")
    if kind not in admin_containers.ASKED:
        raise Refused(f"kind is one of {', '.join(admin_containers.ASKED)}")
    why = admin_containers.missing(kind)
    if why:
        raise Refused(why)
    folders, inside = admin_containers.ASKED[kind]
    given = {key: _inside(spec[key], key, f"({'|'.join(admin_containers.WORK)})/.+") for key in folders if spec.get(key)}
    name = f"iguide-{kind}-{uuid.uuid4().hex[:12]}"
    try:
        argv = admin_containers.argv(kind, name, **given, **{key: spec[key] for key in inside if key in spec})
    except (OSError, TypeError, ValueError) as exc:
        raise Refused(f"a {kind} container cannot be made of this: {exc}") from None
    return _keep(name, argv, given.get(folders[0]) or _root())


def end_host_containers(request: Request, spec: Dict[str, Any]) -> JSONResponse:
    _hosts_only()
    folder = Path(str(spec.get("folder") or "")).resolve()
    if _root() not in folder.parents:
        raise Refused("folder is not under the work root")
    admin_containers.end_here(folder)
    return JSONResponse({"ok": True})


async def health(request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


app = Starlette(routes=[
    Route("/v1/install", _guarded(install), methods=["POST"]),
    Route("/v1/runs", _guarded(start_run), methods=["POST"]),
    Route("/v1/runs/{id}", _guarded(poll_run), methods=["GET"]),
    Route("/v1/runs/{id}", _guarded(delete_run), methods=["DELETE"]),
    Route("/v1/runs/{id}/signal", _guarded(signal_run), methods=["POST"]),
    Route("/v1/egress", _guarded(egress_of), methods=["GET"]),
    Route("/v1/probe", _guarded(probe), methods=["POST"]),
    Route("/v1/kernels", _guarded(start_kernel), methods=["POST"]),
    Route("/v1/kernels/{id}/send", _guarded(send_kernel), methods=["POST"]),
    Route("/v1/kernels/{id}/recv", _guarded(recv_kernel), methods=["GET"]),
    Route("/v1/kernels/{id}", _guarded(delete_kernel), methods=["DELETE"]),
    Route(admin_containers.ROUTE, _guarded(host_containers), methods=["GET"]),
    Route(admin_containers.ROUTE, _guarded(start_host_container), methods=["POST"]),
    Route(f"{admin_containers.ROUTE}/end", _guarded(end_host_containers), methods=["POST"]),
    Route("/health", health, methods=["GET"]),
])


def main(argv: Optional[list] = None) -> None:
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser(prog="python -m gateway.code_exec",
                                     description="The gateway's code execution service (G2).")
    parser.add_argument("--host", default=os.getenv("CODE_EXEC_HOST") or "127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.getenv("CODE_EXEC_PORT")
                                                        or DEFAULT_PORT))
    args = parser.parse_args(argv)
    logging.basicConfig(level=os.getenv("LOG_LEVEL") or "INFO")
    logger.info("code execution service on %s:%s; work root %s; image %s; egress %s",
                args.host, args.port, os.getenv(ce.WORK_ROOT_ENV) or "(unset)",
                executor().image, ce.egress_level())
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", access_log=False,
                lifespan="off")


__all__ = ["app", "main"]
