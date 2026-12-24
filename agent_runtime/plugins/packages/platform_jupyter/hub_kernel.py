"""A live notebook kernel on a JupyterHub user server instead of in the sandbox (stage 193.3).

``notebook_execute`` and the notebook pane drive a kernel through a ``live_kernels.KernelChannel``:
send a kernel message, receive the next one, and three operations (interrupt, restart, shutdown).
The sandbox's bridge provides that over a container's stdin and stdout. This provides it over a
hub: the account's single-user server is started if needed, a session is opened in a folder of
its own for the conversation, and the kernel's websocket carries the same messages
(``notebook.protocol`` reads both). Interrupt and restart are the server's REST calls.

Chosen with ``AGENT_NOTEBOOK_KERNEL=hub`` and the plugin's ``AGENT_PLATFORM_JUPYTER_*`` settings. One
configured account is for local and dev mode only. Measured against a local JupyterHub 6.2.0 (stage 193.3):
the notebook tools ran unchanged, a warm call took 0.06 s, an interrupted cell kept the kernel's
state, and a restart answered in 0.4 to 1.3 s (12 of 12) once it waited as below.

What is different from the sandbox, and the result of a run says so:

- the kernel runs with the hub's packages and network, as the hub's user;
- a file a cell writes is in the hub account's folder, not the conversation's working directory;
- the notebook file stays in the working directory: only the kernel is on the hub.
"""
from __future__ import annotations

import collections
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any, Deque, Dict, Optional
from urllib.parse import quote

from agent_runtime import live_kernels
from agent_runtime.plugins.packages.notebook import protocol

from .hub import Hub, HubError

logger = logging.getLogger(__name__)

NAME = "hub"
FOLDER = "iguide-agent"          # in the hub account's home; one subfolder per conversation
READY_SECONDS = 30               # after a restart, for the new kernel to answer on both channels


class HubChannel(live_kernels.KernelChannel):
    """A kernel on the hub, as a channel the live-kernel host drives."""

    backend = NAME

    def __init__(self, hub: Hub, path: str, kernel: str = "python3") -> None:
        self.hub = hub
        hub.ensure_server()
        folder = path.rsplit("/", 1)[0] if "/" in path else ""
        if folder:
            parts = folder.split("/")
            for i in range(1, len(parts) + 1):
                hub.make_dir("/".join(parts[:i]))
        self.where = folder
        self.session_id, self.kernel_id = hub.start_session(path, kernel)
        self.ws = hub.connect(self.kernel_id)
        self._buf: Deque[Dict[str, Any]] = collections.deque(
            [{"bridge": "ready", "kernel": kernel, "cwd": folder, "where": "hub"}])
        self._closed = False

    def _sign_in_again(self) -> None:
        """A kernel lives longer than the hub token it was started with, which interrupting, restarting and
        ending it need. So it goes on with the token of whoever sends to it now, when they are the same."""
        from . import settings

        try:
            got = settings()
        except HubError:
            return
        if got and got[:2] == (self.hub.url, self.hub.user):
            self.hub.token = got[2]

    def send(self, text: str) -> None:
        self._sign_in_again()
        msg = json.loads(text)
        op = msg.get("op") if isinstance(msg, dict) else None
        if op == "interrupt":
            self.hub.interrupt(self.kernel_id)
        elif op == "restart":
            ok = self.hub.restart(self.kernel_id) and self._answers(READY_SECONDS)
            self._buf.append({"bridge": "restarted"} if ok else
                             {"bridge": "error", "error": "the hub's kernel did not answer after its restart"})
        elif op == "shutdown":
            self.close()
        else:
            try:
                self.ws.send(text)
            except Exception as exc:  # noqa: BLE001 - the websocket closed
                self._closed = True
                raise ConnectionError(f"the hub's kernel websocket closed ({type(exc).__name__})") from None

    def recv(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        if self._buf:
            return self._buf.popleft()
        deadline = time.monotonic() + (timeout if timeout is not None else 3600)
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            try:
                raw = self.ws.recv(timeout=left)
            except TimeoutError:
                raise
            except Exception:  # noqa: BLE001 - closed by the server, the hub, or the culler
                self._closed = True
                raise ConnectionError("the hub's kernel websocket closed") from None
            msg = protocol.read_frame(raw)
            if msg is not None:
                return msg

    def _answers(self, timeout: float) -> bool:
        """Whether the restarted kernel answers. jupyter_server drops a request sent while the new
        kernel is coming up, and its shell can answer before iopub is subscribed again: a request
        whose iopub idle is lost then waits out its whole timeout (measured: 90 s, 1 run in 5).
        So ask kernel_info until its iopub message arrives, as kernel_bridge.nudge does."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            mid = uuid.uuid4().hex
            try:
                self.ws.send(json.dumps({
                    "header": {"msg_id": mid, "username": "iguide-agent", "session": "nudge",
                               "msg_type": "kernel_info_request", "version": protocol.PROTOCOL},
                    "parent_header": {}, "metadata": {}, "channel": "shell", "content": {}, "buffers": []}))
            except Exception:  # noqa: BLE001
                return False
            stop = min(end, time.monotonic() + 1.0)
            while time.monotonic() < stop:
                try:
                    raw = self.ws.recv(timeout=max(0.05, stop - time.monotonic()))
                except TimeoutError:
                    break
                except Exception:  # noqa: BLE001
                    return False
                m = protocol.read_frame(raw) or {}
                if (m.get("parent_header") or {}).get("msg_id") == mid and m.get("channel") == "iopub":
                    return True
        return False

    def alive(self) -> bool:
        return not self._closed

    def execution_state(self) -> Optional[str]:
        """What the hub says this kernel is doing. Cells run from JupyterLab on the same kernel
        show here and nowhere else, and a kernel the hub culled answers 404: 'dead'."""
        if self._closed:
            return "dead"
        try:
            status, body = self.hub.call("GET", f"{self.hub.server_url}api/kernels/{quote(self.kernel_id)}",
                                         ok=(200, 404), timeout=5)
        except HubError:
            return None
        if status == 404:
            return "dead"
        state = str((body or {}).get("execution_state") or "") or None
        # jupyter_server's REST model says "starting" until it sees the kernel's first status
        # message, and a kernel that has run nothing yet may never send one: measured on the I-GUIDE
        # hub, a new kernel still read "starting" 25 s after it had answered. This channel exists
        # only once the kernel answered (the "ready" above), so here that word means idle.
        return "idle" if state == "starting" else state

    def describe_failure(self) -> str:
        return "the hub's kernel websocket closed"

    def close(self) -> None:
        if self._closed and not getattr(self, "session_id", None):
            return
        self._closed = True
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass
        session, self.session_id = self.session_id, None
        if session:
            self.hub.end_session(session)


def allowed() -> Optional[str]:
    """None when a hub kernel may be used here, else why not."""
    from agent_runtime.deployment_mode import DEV, LOCAL, current_mode

    from agent_runtime import identity

    from . import configured, jwt_mode

    if not configured():
        return ("the hub is not configured (AGENT_PLATFORM_JUPYTER_URL, with _AUTH=jwt or _USER and "
                "_TOKEN); notebook_run still runs the notebook in the sandbox")
    if jwt_mode():
        # Each user as themselves (stage 193.7): any mode, for a caller who signed in to the platform and
        # whom the hub has not just turned away (stage 368).
        from . import NO_SIGN_IN, hub_auth, hub_url

        sign_in = hub_auth.presented(identity.current_user())
        return hub_auth.refused(hub_url(), sign_in) if sign_in else NO_SIGN_IN
    if current_mode() not in (LOCAL, DEV):
        return ("one configured hub account is for local and dev mode only; AGENT_PLATFORM_JUPYTER_AUTH=jwt "
                "reaches the hub as each signed-in user")
    return None


def remote_path(workspace: Path, path: str) -> str:
    """Where on the hub a notebook's kernel starts. A notebook copied from the hub (under
    ``hub/``, stage 193.4) starts beside its original, so the files next to it there are next to
    it in the kernel; any other starts in the conversation's own folder."""
    from .hub_files import LOCAL_ROOT, clean_path

    rel = str(path).strip("/")
    if rel.startswith(LOCAL_ROOT + "/"):
        return clean_path(rel[len(LOCAL_ROOT) + 1:])
    return "/".join(p for p in (FOLDER, Path(workspace).name, rel) if p)


def notebook_kernel(notebook: Path) -> str:
    """The kernel a notebook names (its ``kernelspec``, which ``hub_kernels`` sets, stage 193.8),
    else python3. A name the hub lacks is the hub's to refuse, with the ones it has."""
    try:
        meta = json.loads(Path(notebook).read_text(encoding="utf-8")).get("metadata") or {}
        return str((meta.get("kernelspec") or {}).get("name") or "python3").strip() or "python3"
    except (OSError, ValueError, AttributeError):
        return "python3"


def launch(workspace: Path, path: str, hub_factory: Any = None) -> HubChannel:
    """A channel to a new kernel on the hub for the notebook at ``path`` in ``workspace``, started
    where ``remote_path`` says."""
    from . import NO_SIGN_IN, settings

    why = allowed()
    if why:
        raise live_kernels.KernelUnavailable(why)
    try:
        got = settings()
    except HubError as exc:
        raise live_kernels.KernelUnavailable(str(exc)) from None
    if got is None:
        raise live_kernels.KernelUnavailable(NO_SIGN_IN)
    url, user, token = got
    hub = hub_factory(url, user, token) if hub_factory else Hub(url, user, token)
    remote = remote_path(workspace, path)
    try:
        return HubChannel(hub, remote, notebook_kernel(Path(workspace) / path))
    except HubError as exc:
        raise live_kernels.KernelUnavailable(f"the hub did not start a kernel: {exc}") from None
