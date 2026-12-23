"""Live Jupyter kernels in the sandbox, one per notebook of a conversation (architecture stage 210).

Stage 192's ``notebook_run`` runs a notebook from the top in a fresh container each time, with a
stdlib runner: no kernel, no state between calls, and no ``%`` or ``!`` lines. This module keeps a
real IPython kernel alive for a notebook, so cells run one at a time against the state the earlier
ones left, as in Jupyter.

**Where it runs.** In the sandbox the conversation's code already runs in, through the executor
``execute_code`` uses:

- Docker (``DockerCodeExecutor.build_kernel_argv``): the run's posture, network included, held
  open with ``docker run -i``. The dependency cache stays read-only.
- the code execution service (gateway G2, ``AGENT_CODE_EXEC_SERVICE_URL``): the same container,
  started and held by the service (``/v1/kernels``), so the agent still needs no Docker socket.
- local (``AGENT_CODE_EXEC_BACKEND=local``, development only, not a sandbox): a child process of
  the agent's own Python, which then needs ``ipykernel``.

**Its files.** A kernel works in a copy of the conversation's folder, as a run does, and keeps it
for as long as it lives (``KernelFolder``, stage 360). What changed on either side is carried over
before a call's cells run and after them.

**How the agent reaches it.** The container has no network, so the kernel's ZMQ ports cannot be
reached from outside. ``kernel_bridge.py`` runs in the container beside the kernel and relays the
kernel protocol over the container's stdin and stdout, one JSON object per line. A
``KernelChannel`` is the agent's end: ``send`` a message, ``recv`` the next one. The notebook
plugin's protocol client (``plugins/packages/notebook/protocol.py``) runs a cell over it.

**Lifetime.** A kernel is keyed by (conversation workspace, notebook path). It is shut down when
idle for ``AGENT_NOTEBOOK_KERNEL_IDLE_S`` (default 1,800 s), when the process holds more than
``AGENT_NOTEBOOK_KERNELS_MAX`` (default 6; the least recently used goes), on request, or when the
agent process ends: the bridge ends when its stdin closes, and the container with it (``--rm``).
Kernels are process memory: after a restart of the agent a notebook starts a new kernel, and the
tool says so.
"""
from __future__ import annotations

import collections
import contextlib
import json
import logging
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Set, Tuple

from agent_runtime import fork_safe

logger = logging.getLogger(__name__)

IDLE_ENV = "AGENT_NOTEBOOK_KERNEL_IDLE_S"
#: Where a new kernel runs: unset or "sandbox" for the code-execution sandbox; any other value
#: names a launcher a plugin registered (stage 193.3: "hub", platform_jupyter's JupyterHub).
BACKEND_ENV = "AGENT_NOTEBOOK_KERNEL"
SANDBOX = "sandbox"
#: name -> launch(workspace, path) -> KernelChannel, for kernels outside the sandbox.
LAUNCHERS: Dict[str, Callable[..., Any]] = {}
#: name -> whether this request's caller may have a kernel there.
AVAILABLE: Dict[str, Callable[[], bool]] = {}
MAX_ENV = "AGENT_NOTEBOOK_KERNELS_MAX"
START_SECONDS = 120            # from launch to the bridge's "ready"
STDERR_KEEP = 4000             # characters of the bridge's stderr kept for an error message


class KernelUnavailable(RuntimeError):
    """No kernel could be started, with why and what to do instead."""


def bridge_source() -> str:
    """The bridge's text, passed to the sandbox's Python as ``-c``. It is never run here."""
    return (Path(__file__).with_name("kernel_bridge.py")).read_text(encoding="utf-8")


def register_launcher(name: str, launch: Callable[..., Any],
                      available: Optional[Callable[[], bool]] = None) -> None:
    """A plugin's way to run kernels elsewhere than the sandbox: ``launch(workspace, path)``
    returns a ``KernelChannel`` whose first message is ``{"bridge": "ready"}``. ``available()`` says,
    cheaply, whether the caller may have one there; whoever may not has theirs in the sandbox."""
    LAUNCHERS[name] = launch
    if available is not None:
        AVAILABLE[name] = available


def elsewhere(kernel: Optional["LiveKernel"] = None) -> bool:
    """Whether this kernel (or, with none, the next one started) runs outside the sandbox: on a
    backend a plugin registered. A sandbox channel's own ``backend`` names its transport
    ("docker", "service", "local-unsafe"), never "sandbox", so compare with the launchers."""
    if kernel is not None:
        return kernel.backend in LAUNCHERS
    return chosen_backend() != SANDBOX


def chosen_backend() -> str:
    """The backend this caller's new kernels start on: "sandbox", or the launcher ``BACKEND_ENV`` names."""
    name = (os.environ.get(BACKEND_ENV) or SANDBOX).strip().lower() or SANDBOX
    return name if AVAILABLE.get(name, lambda: True)() else SANDBOX


def idle_seconds() -> float:
    try:
        return max(60.0, float(os.getenv(IDLE_ENV) or 1800))
    except ValueError:
        return 1800.0


def max_kernels() -> int:
    try:
        return max(1, int(os.getenv(MAX_ENV) or 6))
    except ValueError:
        return 6


# --- a child process speaking lines -----------------------------------------------------------

class PipeProcess:
    """A child whose stdin takes lines and whose stdout gives lines. A thread reads stdout into a
    queue and another keeps the end of stderr. Used by the agent (local, Docker) and by the code
    execution service, which holds the Docker child for the service backend."""

    def __init__(self, argv: List[str], *, env: Optional[Dict[str, str]] = None,
                 cwd: Optional[str] = None) -> None:
        self.proc = fork_safe.popen(argv, env=env, cwd=cwd, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self._lines: Deque[str] = collections.deque()
        self._cv = threading.Condition()
        self._err: Deque[str] = collections.deque(maxlen=200)
        self._ended = False
        self._send_lock = threading.Lock()   # an interrupt may come from another thread mid-cell
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read_out(self) -> None:
        for raw in iter(self.proc.stdout.readline, b""):
            with self._cv:
                self._lines.append(raw.decode("utf-8", "replace").rstrip("\n"))
                self._cv.notify_all()
        with self._cv:
            self._ended = True
            self._cv.notify_all()

    def _read_err(self) -> None:
        for raw in iter(self.proc.stderr.readline, b""):
            self._err.append(raw.decode("utf-8", "replace"))

    def send_line(self, line: str) -> None:
        try:
            with self._send_lock:
                self.proc.stdin.write((line.rstrip("\n") + "\n").encode("utf-8"))
                self.proc.stdin.flush()
        except (BrokenPipeError, ValueError, OSError) as exc:
            raise ConnectionError(f"the kernel's sandbox has ended ({type(exc).__name__})") from None

    def read_lines(self, wait: float) -> Tuple[List[str], bool]:
        """Whatever lines have arrived, waiting up to ``wait`` s for the first; and whether the
        child's stdout has ended."""
        with self._cv:
            if not self._lines and not self._ended:
                self._cv.wait(timeout=max(0.0, wait))
            out = list(self._lines)
            self._lines.clear()
            return out, self._ended and not out

    def stderr_tail(self) -> str:
        return "".join(self._err)[-STDERR_KEEP:]

    def alive(self) -> bool:
        return self.proc.poll() is None

    def close(self) -> None:
        try:
            self.proc.stdin.close()      # the bridge ends on EOF, and the container with it
        except OSError:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()


# --- the agent's end of a kernel ---------------------------------------------------------------

class KernelChannel:
    """``send`` one kernel message (JSON text), ``recv`` the next message (a dict), ``op`` an
    interrupt, restart or shutdown. ``recv`` raises ``TimeoutError`` when nothing came in time and
    ``ConnectionError`` once the kernel's sandbox has ended."""

    backend = "base"

    def send(self, text: str) -> None:
        raise NotImplementedError

    def recv(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        raise NotImplementedError

    def op(self, name: str) -> None:
        self.send(json.dumps({"op": name}))

    def alive(self) -> bool:
        return True

    def describe_failure(self) -> str:
        return ""

    def close(self) -> None:
        pass


class _Lines(KernelChannel):
    """A channel over a source of lines: parsed into messages, buffered, handed out one by one."""

    def __init__(self) -> None:
        self._buf: Deque[Dict[str, Any]] = collections.deque()

    def _fetch(self, wait: float) -> Tuple[List[str], bool]:
        raise NotImplementedError

    def recv(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        deadline = time.monotonic() + (timeout if timeout is not None else 3600)
        while not self._buf:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            lines, ended = self._fetch(min(left, 10.0))
            for line in lines:
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    self._buf.append(msg)
            if ended and not self._buf:
                raise ConnectionError("the kernel's sandbox has ended")
        return self._buf.popleft()


class PipeChannel(_Lines):
    """Local and Docker: the agent holds the child."""

    def __init__(self, proc: PipeProcess, backend: str) -> None:
        super().__init__()
        self.proc, self.backend = proc, backend

    def send(self, text: str) -> None:
        self.proc.send_line(text)

    def _fetch(self, wait: float) -> Tuple[List[str], bool]:
        return self.proc.read_lines(wait)

    def alive(self) -> bool:
        return self.proc.alive()

    def describe_failure(self) -> str:
        return self.proc.stderr_tail()

    def close(self) -> None:
        try:
            self.op("shutdown")
        except ConnectionError:
            pass
        self.proc.close()


class ServiceChannel(_Lines):
    """The code execution service holds the container; this is its HTTP end (``/v1/kernels``)."""

    backend = "docker"

    def __init__(self, client: Any, spec: Dict[str, Any]) -> None:
        super().__init__()
        self._c = client
        self.id = client.call("POST", "/v1/kernels", json_body=spec, timeout=60)["id"]
        self._ended = False
        self._tail = ""

    def send(self, text: str) -> None:
        try:
            self._c.call("POST", f"/v1/kernels/{self.id}/send", json_body={"lines": [text]}, timeout=30)
        except Exception as exc:  # noqa: BLE001
            raise ConnectionError(f"the code execution service lost the kernel: {exc}") from None

    def _fetch(self, wait: float) -> Tuple[List[str], bool]:
        try:
            got = self._c.call("GET", f"/v1/kernels/{self.id}/recv", params={"wait": round(wait, 2)},
                               timeout=wait + 30)
        except Exception as exc:  # noqa: BLE001
            raise ConnectionError(f"the code execution service lost the kernel: {exc}") from None
        self._ended = bool(got.get("ended"))
        self._tail = str(got.get("stderr") or self._tail)
        return [str(x) for x in got.get("lines") or []], self._ended

    def alive(self) -> bool:
        return not self._ended

    def describe_failure(self) -> str:
        return self._tail

    def close(self) -> None:
        try:
            self._c.call("DELETE", f"/v1/kernels/{self.id}", timeout=30)
        except Exception:  # noqa: BLE001
            pass


# --- its files ---------------------------------------------------------------------------------

def _is_gone(path: Path) -> bool:
    """Whether no file is there. One that cannot be looked at is not gone."""
    try:
        return not stat.S_ISREG(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False


class KernelFolder:
    """A sandboxed kernel's own copy of the conversation's folder (stage 360).

    A kernel outlives a call, so its code can work while the host reads and writes files. In the
    conversation's own folder it could put a link in the place of a file between the host's look at
    it and its use. Here the host copies by descriptor, following no link (``_copy_tree``), and the
    conversation's folder holds only what the host wrote."""

    def __init__(self, workspace: Path) -> None:
        self.workspace = Path(workspace).resolve()
        # Named as the conversations' folders are: the code execution service mounts no other, and
        # their sweep takes one that an agent left behind when it ended.
        self.path = Path(tempfile.mkdtemp(prefix="agentws_kernel_", dir=self.workspace.parent))
        #: For each of the two, its files as they were the last time.
        self._seen: Dict[Path, Dict[str, Tuple[int, int]]] = {self.path: {}, self.workspace: {}}
        self._lock = threading.Lock()

    def exchange(self, last: bool = False) -> Set[str]:
        """Carry over what changed since the last time: first what the kernel did goes to the
        conversation's folder, where it replaces what is there, then what others did there comes in
        (not the ``last`` time). Names what could not be copied."""
        from agent_runtime import code_execution as ce

        with self._lock:
            if not (self.path.is_dir() and self.workspace.is_dir()):
                return set()
            os.utime(self.path)                          # in use, for the sweep
            ce.drop_links(self.path)
            self._delete_what_the_kernel_deleted()
            failed = self._carry(self.path, self.workspace)
            return failed if last else failed | self._carry(self.workspace, self.path)

    def _carry(self, src: Path, dst: Path) -> Set[str]:
        from agent_runtime import code_execution as ce

        now, before = ce._stat_map(src), self._seen[src]
        same = {rel for rel, sig in now.items() if before.get(rel) == sig}
        failed = ce._copy_tree(src, dst, skip=same) if len(same) < len(now) else set()
        self._seen[src] = {rel: sig for rel, sig in now.items() if rel not in failed}
        copied = now.keys() - same - failed
        if copied:
            there = ce._stat_map(dst)
            self._seen[dst].update({rel: there[rel] for rel in copied if rel in there})
        return failed

    def _delete_what_the_kernel_deleted(self) -> None:
        """A file that a cell deleted goes from the conversation's folder too, unless it was changed
        there since. (A folder that a cell made unreadable has lost no files.)"""
        from agent_runtime import code_execution as ce

        gone = [rel for rel in self._seen[self.path].keys() - ce._stat_map(self.path).keys()
                if _is_gone(self.path / rel)]
        if not gone:
            return
        seen, there = self._seen[self.workspace], ce._stat_map(self.workspace)
        for rel in gone:
            if rel in there and there[rel] == seen.get(rel):
                with contextlib.suppress(OSError):
                    (self.workspace / rel).unlink()

    def close(self) -> None:
        """Once the kernel has ended: keep what it did since the last call, and remove the folder."""
        failed = self.exchange(last=True)
        if failed:
            logger.warning("not kept from a notebook's kernel: %s", ", ".join(sorted(failed)[:10]))
        shutil.rmtree(self.path, ignore_errors=True)


# --- starting one ------------------------------------------------------------------------------

def _launch(executor: Any, workspace: Path, cwd: str, deps_cache: Optional[Path]) -> KernelChannel:
    """A channel to a new bridge for this executor's backend, before the kernel is ready."""
    from agent_runtime import code_execution as ce

    source = bridge_source()
    if isinstance(executor, ce.ServiceCodeExecutor):
        spec = {"workspace": str(workspace), "cwd": cwd,
                "deps_cache": str(deps_cache) if deps_cache else None,
                "turn": ce._current_turn_id(), "egress_profile": ce.user_egress_profile()}
        try:
            return ServiceChannel(executor._client, spec)
        except Exception as exc:  # noqa: BLE001
            raise KernelUnavailable(f"the code execution service did not start a kernel: {exc}") from None
    if isinstance(executor, ce.DockerCodeExecutor):
        name = f"agentkernel_{uuid.uuid4().hex[:12]}"
        from agent_runtime import user_packages

        user_deps = user_packages.for_run(executor)
        argv = executor.build_kernel_argv(workspace, name, source, cwd, deps_cache,
                                          turn=ce._current_turn_id(),
                                          egress_profile=ce.user_egress_profile(),
                                          **({"user_deps": user_deps} if user_deps else {}))
        return PipeChannel(PipeProcess(argv), "docker")
    if isinstance(executor, ce.LocalSubprocessExecutor):
        runtime = tempfile.mkdtemp(prefix="agentkernel_")
        paths = [str(deps_cache)] if deps_cache is not None else []
        env = {"PATH": os.environ.get("PATH", ""), "HOME": runtime,
               "JUPYTER_RUNTIME_DIR": os.path.join(runtime, "rt"),
               "IPYTHONDIR": os.path.join(runtime, "ipython")}
        if paths:
            env["PYTHONPATH"] = os.pathsep.join(paths)
        where = str((workspace / cwd).resolve()) if cwd else str(workspace.resolve())
        return PipeChannel(PipeProcess([sys.executable or "python", "-c", source, where],
                                       env=env, cwd=where), "local-unsafe")
    raise KernelUnavailable(getattr(executor, "_reason", "") or
                            "code execution is off here, so there is no sandbox to hold a kernel")


def _wait_ready(channel: KernelChannel, timeout: float) -> Dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            channel.close()
            raise KernelUnavailable(f"the kernel did not start within {int(timeout)} s")
        try:
            msg = channel.recv(timeout=left)
        except TimeoutError:
            continue
        except ConnectionError:
            tail = channel.describe_failure().strip()
            channel.close()
            raise KernelUnavailable("the kernel's sandbox ended while starting"
                                    + (f": {tail[-800:]}" if tail else "")) from None
        state = msg.get("bridge")
        if state == "ready":
            return msg
        if state == "error":
            channel.close()
            raise KernelUnavailable(str(msg.get("error") or "the kernel did not start"))


# --- the registry ------------------------------------------------------------------------------

@dataclass
class LiveKernel:
    key: Tuple[str, str]
    channel: KernelChannel
    started: float = field(default_factory=time.monotonic)
    last_used: float = field(default_factory=time.monotonic)
    session: str = field(default_factory=lambda: uuid.uuid4().hex)
    lock: threading.Lock = field(default_factory=threading.Lock)
    executed: int = 0              # cells run since the kernel (re)started
    ran: set = field(default_factory=set)   # which cells (by index) ran since then
    folder: Optional[KernelFolder] = None   # None: it runs elsewhere, where the files are its own

    @property
    def backend(self) -> str:
        return self.channel.backend

    def touch(self) -> None:
        self.last_used = time.monotonic()

    def exchange(self) -> Set[str]:
        return self.folder.exchange() if self.folder else set()

    def status(self) -> Dict[str, Any]:
        now = time.monotonic()
        return {"state": "running" if self.channel.alive() else "dead", "backend": self.backend,
                "up_seconds": int(now - self.started), "idle_seconds": int(now - self.last_used),
                "cells_run": self.executed, "shuts_down_after_idle_seconds": int(idle_seconds())}


_LOCK = threading.Lock()
_KERNELS: Dict[Tuple[str, str], LiveKernel] = {}
_reaper: Optional[threading.Thread] = None


def _key(workspace: Path, path: str) -> Tuple[str, str]:
    return (str(Path(workspace).resolve()), str(path).strip("/"))


def get(workspace: Path, path: str) -> Optional[LiveKernel]:
    reap()
    with _LOCK:
        kernel = _KERNELS.get(_key(workspace, path))
    if kernel is not None and not kernel.channel.alive():
        shutdown(workspace, path)
        return None
    return kernel


def start(workspace: Path, path: str, *, executor: Any = None,
          deps_cache: Optional[Path] = None) -> Tuple[LiveKernel, List[str]]:
    """A new kernel for the notebook at ``path`` (relative to ``workspace``), replacing one that
    was there. Returns it and the notebooks whose kernels were shut down to make room."""
    from agent_runtime import code_execution as ce

    executor = executor if executor is not None else ce.get_code_executor()
    shutdown(workspace, path)
    evicted = _make_room()
    parent = Path(path).parent.as_posix()
    cwd = "" if parent in (".", "") else parent.strip("/")
    backend, folder = chosen_backend(), None
    try:
        if backend == SANDBOX:
            folder = KernelFolder(workspace)
            folder.exchange()
            channel = _launch(executor, folder.path, cwd, deps_cache)
        elif backend in LAUNCHERS:
            channel = LAUNCHERS[backend](Path(workspace), str(path))
        else:
            raise KernelUnavailable(f"{BACKEND_ENV}={backend!r} names no kernel backend; known: "
                                    f"{', '.join([SANDBOX, *sorted(LAUNCHERS)])}")
        _wait_ready(channel, START_SECONDS)
    except BaseException:
        if folder:
            folder.close()
        raise
    kernel = LiveKernel(key=_key(workspace, path), channel=channel, folder=folder)
    with _LOCK:
        _KERNELS[kernel.key] = kernel
    _ensure_reaper()
    logger.info("Live kernel started for %s (%s)", path, channel.backend)
    return kernel, evicted


def shutdown(workspace: Path, path: str) -> bool:
    with _LOCK:
        kernel = _KERNELS.pop(_key(workspace, path), None)
    if kernel is None:
        return False
    try:
        kernel.channel.close()
    except Exception:  # noqa: BLE001 - it is going either way
        pass
    if kernel.folder:
        kernel.folder.close()
    return True


def kernels_in(workspace: Path) -> Dict[str, LiveKernel]:
    root = str(Path(workspace).resolve())
    with _LOCK:
        return {k[1]: v for k, v in _KERNELS.items() if k[0] == root}


def shutdown_all() -> int:
    with _LOCK:
        keys = list(_KERNELS)
    for root, path in keys:
        shutdown(Path(root), path)
    return len(keys)


def _make_room() -> List[str]:
    gone: List[str] = []
    while True:
        with _LOCK:
            if len(_KERNELS) < max_kernels():
                return gone
            oldest = min(_KERNELS.values(), key=lambda k: k.last_used)
        shutdown(Path(oldest.key[0]), oldest.key[1])
        gone.append(oldest.key[1])


def reap(now: Optional[float] = None) -> List[str]:
    """Shut down kernels idle past the limit, and ones whose sandbox has ended."""
    now = time.monotonic() if now is None else now
    limit = idle_seconds()
    with _LOCK:
        stale = [k for k, v in _KERNELS.items()
                 if (now - v.last_used > limit and not v.lock.locked()) or not v.channel.alive()]
    for root, path in stale:
        shutdown(Path(root), path)
    return [p for _, p in stale]


def _ensure_reaper() -> None:
    global _reaper
    with _LOCK:
        if _reaper is not None and _reaper.is_alive():
            return

        def loop() -> None:
            while True:
                time.sleep(60)
                try:
                    reap()
                except Exception:  # noqa: BLE001 - the reaper never dies of one kernel
                    logger.warning("kernel reaper: %s", sys.exc_info()[1])

        _reaper = threading.Thread(target=loop, name="kernel-reaper", daemon=True)
        _reaper.start()


__all__ = ["KernelChannel", "KernelUnavailable", "LiveKernel", "PipeChannel", "PipeProcess",
           "ServiceChannel", "bridge_source", "get", "kernels_in", "reap", "shutdown",
           "shutdown_all", "start"]
