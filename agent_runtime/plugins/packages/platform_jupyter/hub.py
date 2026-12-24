"""A small client for one JupyterHub account: start its server, upload files, run a notebook's code
cells in a fresh kernel over the kernel websocket, and clean up (architecture stage 193).

Only the standard JupyterHub and Jupyter Server REST APIs and the kernel messaging protocol (v5.3)
are used, so any hub the platform runs will do. The websocket asks for no subprotocol, so
jupyter_server uses its default ("legacy") framing: a JSON text frame per message, with its
``channel``, and a binary frame for a message with buffers. ``v1.kernel.websocket.jupyter.org`` is
offered only to a client that asks for it. Checked against JupyterHub 6.2 and jupyter_server 2.21's
sources and run against a real jupyter_server 2.21 with ipykernel 7.4 (stage 193.1). The token is sent only to
the configured host, never in a URL, with redirects off, and never appears in a result or an error.
"""
from __future__ import annotations

import base64
import io
import os
import shutil
import time
from pathlib import Path
from typing import Any, BinaryIO, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

from agent_runtime import turn_control
from agent_runtime.plugins.packages.notebook import protocol
from agent_runtime.plugins.packages.notebook.protocol import (PROTOCOL, expression_value,  # noqa: F401
                                                              read_frame)



#: The most one transfer between the agent and the hub may move: a file sent for a run, what a run
#: copies back, a hub_fetch or a hub_save. 50 MB until stage 335, when the user asked for 5 GB.
TRANSFER_MB = 5 * 1024
#: One upload request. A file larger than this goes in pieces through jupyter_server's chunked
#: save, so no file is ever held whole in the agent's memory; a 413 halves the piece.
CHUNK_BYTES = 8 * 2 ** 20
#: JupyterLab uploads in 1 MiB pieces, so a hub whose proxy lets its own users upload passes these.
MIN_CHUNK_BYTES = 2 ** 20
#: Left free on the agent's disk after a download: the VM's root disk filled once (2026-11-27).
DISK_RESERVE_BYTES = 2 * 2 ** 30


def size_text(mb: int) -> str:
    return f"{mb // 1024} GB" if mb >= 1024 and mb % 1024 == 0 else f"{mb} MB"


class HubError(RuntimeError):
    """The hub or the account's server refused or failed, said without the token."""


def _quote_path(path: str) -> str:
    return "/".join(quote(part) for part in str(path).strip("/").split("/"))


class Hub:
    """One account on one hub. ``http`` and ``ws_connect`` are injectable for tests."""

    def __init__(self, url: str, user: str, token: str, *,
                 http: Optional[Callable[..., Any]] = None,
                 ws_connect: Optional[Callable[..., Any]] = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.url = url.rstrip("/")
        self.user = user
        self.token = token
        self._http = http
        self._ws_connect = ws_connect
        self._sleep = sleep
        self.server_url = ""

    # --- transport ---------------------------------------------------------------------------

    def _headers(self) -> Dict[str, str]:
        return {"Authorization": f"token {self.token}"}

    def _scrub(self, text: Any) -> str:
        return str(text or "").replace(self.token, "[token]") if self.token else str(text or "")

    def request(self, method: str, url: str, *, body: Any = None, ok: Tuple[int, ...] = (200, 201, 202, 204),
                timeout: float = 60) -> Any:
        """The payload of an answer whose status is in ``ok``; anything else is a HubError."""
        return self.call(method, url, body=body, ok=ok, timeout=timeout)[1]

    def call(self, method: str, url: str, *, body: Any = None, ok: Tuple[int, ...] = (200, 201, 202, 204),
             timeout: float = 60) -> Tuple[int, Any]:
        """``(status, payload)``. A 404 the caller accepts still has a body (jupyter_server's
        ``{"message": ...}``), so a caller that means "is it there" reads the status."""
        if self._http is not None:
            status, payload = self._http(method, url, body)
        else:
            import requests

            try:
                resp = requests.request(method, url, headers=self._headers(),
                                        json=body if body is not None else None,
                                        timeout=timeout, allow_redirects=False)
            except requests.RequestException as exc:
                raise HubError(f"{method} {urlsplit(url).path} could not reach the hub "
                               f"({type(exc).__name__})") from None
            status = resp.status_code
            try:
                payload = resp.json() if resp.content else None
            except ValueError:
                payload = resp.text[:300]
        if status not in ok:
            detail = payload.get("message") if isinstance(payload, dict) else payload
            raise HubError(self._scrub(f"{method} {urlsplit(url).path} answered HTTP {status}: "
                                       f"{str(detail or '')[:300]}"))
        return status, payload

    # --- the account's server ------------------------------------------------------------------

    def ensure_server(self, timeout_s: float = 180) -> str:
        """The account's default server's URL, starting it and waiting until it is ready."""
        api = f"{self.url}/hub/api/users/{quote(self.user)}"
        deadline = time.monotonic() + timeout_s
        started = False
        while True:
            model = self.request("GET", api) or {}
            server = (model.get("servers") or {}).get("") or {}
            if server.get("ready"):
                self.server_url = self._server_url(server)
                return self.server_url
            if started and not server.get("pending"):
                # Started and then gone: the spawner failed. Waiting longer changes nothing.
                raise HubError("the account's server failed to start; the hub's spawner gave up "
                               "(its log on the hub says why)")
            if not started and not server.get("pending"):
                self.request("POST", f"{api}/server", body={}, ok=(201, 202))
                started = True
                continue
            if time.monotonic() >= deadline:
                raise HubError(f"the account's server did not become ready within {int(timeout_s)} s")
            self._sleep(2)

    def _server_url(self, server: Dict[str, Any]) -> str:
        """The server model's ``url`` is a path that already carries the hub's base path
        (``/jupyter/user/<u>/``), so it is joined to the hub's origin, not to its URL."""
        hub = urlsplit(self.url)
        full = server.get("full_url")
        if full and urlsplit(full).netloc and urlsplit(full).netloc != hub.netloc:
            raise HubError(f"the hub serves the account's server on its own host "
                           f"({urlsplit(full).hostname}), and the token is sent to "
                           f"{hub.hostname} only")
        path = server.get("url") or f"{hub.path.rstrip('/')}/user/{quote(self.user)}/"
        url = f"{hub.scheme}://{hub.netloc}/{path.lstrip('/')}"
        return url if url.endswith("/") else url + "/"

    # --- files ---------------------------------------------------------------------------------

    def _contents(self, path: str) -> str:
        return f"{self.server_url}api/contents/{_quote_path(path)}"

    def stat(self, path: str) -> Dict[str, Any]:
        """The contents model of ``path`` without its content: ``type`` (directory, notebook or
        file), ``size``, ``last_modified``. A missing path is a HubError saying so."""
        status, got = self.call("GET", self._contents(path) + "?content=0", ok=(200, 404))
        if status == 404:
            raise HubError(f"there is no {path or 'home folder'!r} on the hub")
        return got or {}

    def list_dir(self, path: str) -> List[Dict[str, Any]]:
        """A folder's entries (``name``, ``path``, ``type``, ``size``, ``last_modified``), as the
        server lists them: hidden files are left out by jupyter_server itself."""
        got = self.request("GET", self._contents(path) + "?content=1") or {}
        if got.get("type") != "directory":
            raise HubError(f"{path!r} is a {got.get('type') or 'file'}, not a folder")
        return [{k: e.get(k) for k in ("name", "path", "type", "size", "last_modified")}
                for e in got.get("content") or []]

    def read_notebook(self, path: str) -> Dict[str, Any]:
        got = self.request("GET", self._contents(path) + "?content=1&type=notebook", timeout=120) or {}
        content = got.get("content")
        if not isinstance(content, dict):
            raise HubError(f"{path!r} did not come back as a notebook")
        return content

    def read_file(self, path: str) -> bytes:
        got = self.request("GET", self._contents(path) + "?content=1&type=file&format=base64",
                           timeout=300) or {}
        if got.get("format") != "base64" or not isinstance(got.get("content"), str):
            raise HubError(f"{path!r} did not come back as a file")
        return base64.b64decode(got["content"])

    # --- writes (stage 193.6): each is one call of the server's contents API ----------------------

    def rename(self, path: str, new_path: str) -> Dict[str, Any]:
        """Rename or move: jupyter_server answers 409 when ``new_path`` exists, so nothing is
        overwritten this way."""
        return self.request("PATCH", self._contents(path), body={"path": new_path}, ok=(200,)) or {}

    def remove(self, path: str) -> None:
        """Delete, to the server's trash where it keeps one (``delete_to_trash``, its default)."""
        status, _ = self.call("DELETE", self._contents(path), ok=(204, 404))
        if status == 404:
            raise HubError(f"there is no {path!r} on the hub")

    def copy(self, path: str, to_folder: str) -> Dict[str, Any]:
        """A copy of ``path`` in ``to_folder``, named by the server (``name-Copy1.ext``)."""
        return self.request("POST", self._contents(to_folder), body={"copy_from": path}, ok=(201,)) or {}

    def new_untitled(self, folder: str, kind: str = "notebook") -> Dict[str, Any]:
        return self.request("POST", self._contents(folder), body={"type": kind}, ok=(201,)) or {}

    def checkpoints(self, path: str) -> List[Dict[str, Any]]:
        return self.request("GET", self._contents(path) + "/checkpoints") or []

    def create_checkpoint(self, path: str) -> Dict[str, Any]:
        return self.request("POST", self._contents(path) + "/checkpoints", ok=(201,)) or {}

    def restore_checkpoint(self, path: str, checkpoint_id: str) -> None:
        self.request("POST", self._contents(path) + f"/checkpoints/{quote(checkpoint_id)}", ok=(204,))

    def make_dir(self, path: str) -> None:
        self.request("PUT", self._contents(path), body={"type": "directory"}, ok=(200, 201))

    def put_notebook(self, path: str, nb: Dict[str, Any]) -> None:
        self.request("PUT", self._contents(path), body={"type": "notebook", "format": "json", "content": nb},
                     ok=(200, 201))

    def put_file(self, path: str, data: bytes) -> None:
        self._put_stream(path, io.BytesIO(data), len(data))

    def put_path(self, path: str, source: Any) -> int:
        """Upload a local file without reading it whole into memory; returns its size."""
        source = Path(source)
        size = source.stat().st_size
        with open(source, "rb") as fh:
            self._put_stream(path, fh, size)
        return size

    def _put_stream(self, path: str, fh: BinaryIO, size: int) -> None:
        """One PUT when the file fits a piece, else jupyter_server's chunked save (``chunk`` 1
        writes, 2… append, -1 appends the last). A 413 from a proxy halves the piece and resends
        it; below JupyterLab's own 1 MiB the hub is refusing uploads altogether. Of an upload that
        ends early, by Stop too, nothing is left there: half a file would pass for the whole one."""
        url = self._contents(path)
        step, offset, n = CHUNK_BYTES, 0, 0
        try:
            while True:
                fh.seek(offset)
                piece = fh.read(step)
                last = offset + len(piece) >= size
                body: Dict[str, Any] = {"type": "file", "format": "base64",
                                        "content": base64.b64encode(piece).decode("ascii")}
                if not (n == 0 and last):
                    body["chunk"] = -1 if last else n + 1
                status, _ = self.call("PUT", url, body=body, ok=(200, 201, 413), timeout=300)
                if status == 413:
                    if step <= MIN_CHUNK_BYTES:
                        raise HubError(f"PUT {urlsplit(url).path} answered HTTP 413 for a "
                                       f"{step // 2 ** 20} MiB piece; the hub refuses uploads of that size")
                    step = max(MIN_CHUNK_BYTES, step // 2)
                    continue
                n += 1
                offset += len(piece)
                if last:
                    return
                turn_control.raise_if_cancelled()
        except BaseException:
            if n:
                self.delete(path)
            raise

    def download(self, path: str, dest: Any) -> int:
        """Copy a hub file to ``dest`` without holding it in memory (the server's ``files/``
        endpoint, streamed); returns its size. A partial copy is never left at ``dest``."""
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        if self._http is not None:          # an injected transport has no streaming
            part.write_bytes(self.read_file(path))
            os.replace(part, dest)
            return dest.stat().st_size
        import requests

        url = f"{self.server_url}files/{_quote_path(path)}"
        where = urlsplit(url).path
        written = 0
        try:
            # As it is stored, not packed on the way, so that Content-Length is the file's size.
            with requests.get(url, headers={**self._headers(), "Accept-Encoding": "identity"}, stream=True, timeout=300,
                              allow_redirects=False) as resp:
                if resp.status_code != 200:
                    raise HubError(self._scrub(f"GET {where} answered HTTP {resp.status_code}"))
                expected = int(resp.headers.get("Content-Length") or 0)
                free = shutil.disk_usage(dest.parent).free
                if expected and free - expected < DISK_RESERVE_BYTES:
                    raise HubError(f"{path} is {expected / 2 ** 30:.1f} GB and the agent's disk has "
                                   f"{free / 2 ** 30:.1f} GB free; it stays on the hub")
                with open(part, "wb") as out:
                    for block in resp.iter_content(2 ** 20):
                        turn_control.raise_if_cancelled()
                        out.write(block)
                        written += len(block)
                        if written > (expected or TRANSFER_MB * 2 ** 20):
                            raise HubError(f"{path} is larger than the hub said; it stays on the hub")
            if expected and written != expected:
                raise HubError(f"GET {where} ended after {written} of {expected} bytes")
            os.replace(part, dest)
        except requests.RequestException as exc:
            raise HubError(f"GET {where} could not reach the hub ({type(exc).__name__})") from None
        finally:
            part.unlink(missing_ok=True)
        return written

    def delete(self, path: str) -> bool:
        try:
            self.request("DELETE", self._contents(path), ok=(204, 404))
            return True
        except HubError:
            return False

    # --- kernels -------------------------------------------------------------------------------

    def start_session(self, path: str, kernel: str) -> Tuple[str, str]:
        """``(session id, kernel id)`` for a new kernel whose working directory is the notebook's."""
        try:
            got = self.request("POST", f"{self.server_url}api/sessions",
                               body={"path": path, "name": path.rsplit("/", 1)[-1], "type": "notebook",
                                     "kernel": {"name": kernel}}, ok=(200, 201))
        except HubError as exc:
            if "HTTP 501" not in str(exc):
                raise
            # jupyter_server answers 501 for a kernel it does not have.
            raise HubError(f"the hub has no kernel {kernel!r}; it has {self.kernel_names() or 'none listed'}. "
                           "Set the notebook's kernelspec to one of them") from None
        return got["id"], got["kernel"]["id"]

    def kernel_names(self) -> List[str]:
        try:
            specs = self.request("GET", f"{self.server_url}api/kernelspecs") or {}
        except HubError:
            return []
        return sorted((specs.get("kernelspecs") or {}).keys())

    def kernel_specs(self) -> List[Dict[str, Any]]:
        """The server's kernels (stage 193.8): ``name``, ``display_name``, ``language``, with
        ``default`` on the server's own default."""
        specs = self.request("GET", f"{self.server_url}api/kernelspecs") or {}
        default = specs.get("default")
        out = []
        for name, spec in sorted((specs.get("kernelspecs") or {}).items()):
            info = (spec or {}).get("spec") or {}
            out.append({"name": name, "display_name": str(info.get("display_name") or name),
                        "language": str(info.get("language") or ""),
                        **({"default": True} if name == default else {})})
        return out

    def restart(self, kernel_id: str) -> bool:
        try:
            self.request("POST", f"{self.server_url}api/kernels/{quote(kernel_id)}/restart", ok=(200,),
                         timeout=120)
            return True
        except HubError:
            return False

    def exists(self, path: str) -> bool:
        """Whether the contents API still finds ``path`` (an unreachable server counts as yes)."""
        try:
            return self.call("GET", self._contents(path) + "?content=0", ok=(200, 404))[0] == 200
        except HubError:
            return True

    def end_session(self, session_id: str) -> None:
        try:
            self.request("DELETE", f"{self.server_url}api/sessions/{quote(session_id)}", ok=(204, 404))
        except HubError:
            pass

    def interrupt(self, kernel_id: str) -> None:
        try:
            self.request("POST", f"{self.server_url}api/kernels/{quote(kernel_id)}/interrupt", ok=(204,))
        except HubError:
            pass

    def connect(self, kernel_id: str, session: str = "") -> Any:
        """The kernel's channels, in jupyter_server's default ("legacy") framing: no subprotocol is
        asked for, so each message is one JSON text frame carrying its ``channel``, or a binary
        frame when it has buffers (``read_frame``)."""
        parts = urlsplit(self.server_url)
        scheme = "wss" if parts.scheme == "https" else "ws"
        url = f"{scheme}://{parts.netloc}{parts.path}api/kernels/{quote(kernel_id)}/channels"
        if session:
            url += f"?session_id={quote(session)}"
        if self._ws_connect is not None:
            return self._ws_connect(url, self._headers())
        from websockets.sync.client import connect

        try:
            return connect(url, additional_headers=self._headers(), max_size=64 * 2 ** 20,
                           open_timeout=30)
        except Exception as exc:  # noqa: BLE001
            raise HubError(f"the kernel's websocket could not be opened ({type(exc).__name__})") from None


def execute(ws: Any, code: str, session: str, timeout_s: float,
            clock: Callable[[], float] = time.monotonic, **kw: Any) -> Dict[str, Any]:
    """``protocol.execute`` over the hub's websocket; a closed channel is a HubError."""
    try:
        return protocol.execute(ws, code, session, timeout_s, clock=clock, **kw)
    except protocol.ChannelClosed as exc:
        raise HubError(str(exc).replace("channel", "websocket")) from None
