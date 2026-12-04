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

import ast
import base64
import json
import struct
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

PROTOCOL = "5.3"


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
        self._token = token
        self._http = http
        self._ws_connect = ws_connect
        self._sleep = sleep
        self.server_url = ""

    # --- transport ---------------------------------------------------------------------------

    def _headers(self) -> Dict[str, str]:
        return {"Authorization": f"token {self._token}"}

    def _scrub(self, text: Any) -> str:
        return str(text or "").replace(self._token, "[token]") if self._token else str(text or "")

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

    def make_dir(self, path: str) -> None:
        self.request("PUT", self._contents(path), body={"type": "directory"}, ok=(200, 201))

    def put_notebook(self, path: str, nb: Dict[str, Any]) -> None:
        self.request("PUT", self._contents(path), body={"type": "notebook", "format": "json", "content": nb},
                     ok=(200, 201))

    def put_file(self, path: str, data: bytes) -> None:
        self.request("PUT", self._contents(path),
                     body={"type": "file", "format": "base64", "content": base64.b64encode(data).decode("ascii")},
                     ok=(200, 201))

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


def read_frame(raw: Any) -> Optional[Dict[str, Any]]:
    """One message from a legacy-framed kernel websocket. A text frame is the message's JSON. A
    binary frame (a message with buffers, e.g. a widget's) is jupyter_server's
    ``serialize_binary_message``: a big-endian uint32 count of offsets, the offsets, then the JSON
    and the buffers; only the JSON is read. Anything unreadable is None and skipped."""
    if isinstance(raw, dict):
        return raw
    try:
        if isinstance(raw, (bytes, bytearray)):
            data = bytes(raw)
            if data[:1] in (b"{", b" "):
                return json.loads(data.decode("utf-8"))
            (count,) = struct.unpack("!I", data[:4])
            offsets = struct.unpack(f"!{count}I", data[4:4 + 4 * count])
            end = offsets[1] if count > 1 else len(data)
            return json.loads(data[offsets[0]:end].decode("utf-8"))
        return json.loads(raw)
    except (ValueError, struct.error, IndexError, UnicodeDecodeError):
        return None


def _send(ws: Any, msg: Dict[str, Any]) -> None:
    try:
        ws.send(json.dumps(msg))
    except Exception as exc:  # noqa: BLE001
        raise HubError(f"the kernel's websocket closed ({type(exc).__name__})") from None


def execute(ws: Any, code: str, session: str, timeout_s: float,
            clock: Callable[[], float] = time.monotonic, *, silent: bool = False,
            user_expressions: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Run one cell's code on an open kernel channel. ``{outputs, status, execution_count,
    timed_out, user_expressions}`` with outputs in nbformat's shape.

    The request is done when both its ``execute_reply`` (shell) and its ``status: idle`` (iopub)
    have arrived, in either order: the two channels are not ordered with respect to each other, and
    iopub output can still arrive after the reply. Only messages whose parent is this request
    count. A ``silent`` request (the host's own, never a cell) runs without history or a count."""
    msg_id = uuid.uuid4().hex
    _send(ws, {
        "header": {"msg_id": msg_id, "username": "iguide-agent", "session": session,
                   "msg_type": "execute_request", "version": PROTOCOL,
                   "date": datetime.now(timezone.utc).isoformat()},
        "parent_header": {}, "metadata": {}, "channel": "shell", "buffers": [],
        "content": {"code": code, "silent": silent, "store_history": not silent,
                    "user_expressions": user_expressions or {},
                    "allow_stdin": False, "stop_on_error": not silent},
    })
    outputs: List[Dict[str, Any]] = []
    status, count, replied, idle = "ok", None, False, False
    expressions: Dict[str, Any] = {}
    clear_pending = False
    deadline = clock() + timeout_s

    def _gone() -> Dict[str, Any]:
        return {"outputs": _finish(outputs), "status": "error", "execution_count": count,
                "timed_out": True, "user_expressions": expressions}

    while not (replied and idle):
        left = deadline - clock()
        if left <= 0:
            return _gone()
        try:
            raw = ws.recv(timeout=left)
        except TimeoutError:
            return _gone()
        except Exception as exc:  # noqa: BLE001 - the socket closed under the request
            raise HubError(f"the kernel's websocket closed during a request ({type(exc).__name__})") from None
        msg = read_frame(raw)
        if not isinstance(msg, dict) or (msg.get("parent_header") or {}).get("msg_id") != msg_id:
            continue
        kind = (msg.get("header") or {}).get("msg_type") or msg.get("msg_type")
        content = msg.get("content") or {}
        if clear_pending and kind in ("stream", "display_data", "execute_result", "error"):
            # clear_output(wait=True): the clear happens when the next output arrives.
            outputs.clear()
            clear_pending = False
        if kind == "stream":
            if outputs and outputs[-1].get("output_type") == "stream" and outputs[-1]["name"] == content.get("name"):
                outputs[-1]["text"] += content.get("text", "")
            else:
                outputs.append({"output_type": "stream", "name": content.get("name", "stdout"),
                                "text": content.get("text", "")})
        elif kind == "display_data":
            out = {"output_type": "display_data", "data": content.get("data") or {},
                   "metadata": content.get("metadata") or {}}
            shown = (content.get("transient") or {}).get("display_id")
            if shown:
                out["_display_id"] = shown
            outputs.append(out)
        elif kind == "update_display_data":
            # Updates the earlier display with the same display_id in place; adds nothing.
            shown = (content.get("transient") or {}).get("display_id")
            for out in outputs:
                if shown and out.get("_display_id") == shown:
                    out["data"] = content.get("data") or {}
                    out["metadata"] = content.get("metadata") or {}
        elif kind == "execute_result":
            count = content.get("execution_count", count)
            outputs.append({"output_type": "execute_result", "execution_count": count,
                            "data": content.get("data") or {}, "metadata": content.get("metadata") or {}})
        elif kind == "error":
            outputs.append({"output_type": "error", "ename": content.get("ename", ""),
                            "evalue": content.get("evalue", ""), "traceback": content.get("traceback") or []})
        elif kind == "clear_output":
            if content.get("wait"):
                clear_pending = True
            else:
                outputs.clear()
        elif kind == "execute_input":
            count = content.get("execution_count", count)
        elif kind == "execute_reply":
            replied = True
            status = content.get("status", "ok")
            count = content.get("execution_count", count)
            expressions = content.get("user_expressions") or {}
        elif kind == "status" and content.get("execution_state") == "idle":
            idle = True
    return {"outputs": _finish(outputs), "status": status, "execution_count": count,
            "timed_out": False, "user_expressions": expressions}


def _finish(outputs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    done = []
    for out in outputs:
        out = {k: v for k, v in out.items() if k != "_display_id"}
        if out.get("output_type") == "stream" and isinstance(out.get("text"), str):
            out["text"] = out["text"].splitlines(True)
        done.append(out)
    return done


def expression_value(reply: Dict[str, Any], name: str) -> Any:
    """A user expression's value from an execute_reply, read back from its ``text/plain`` repr, or
    None when the kernel could not evaluate it (another language, an error)."""
    got = (reply.get("user_expressions") or {}).get(name) or {}
    if got.get("status") != "ok":
        return None
    try:
        return ast.literal_eval(str((got.get("data") or {}).get("text/plain", "")))
    except (ValueError, SyntaxError):
        return None
