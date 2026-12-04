"""A small client for one JupyterHub account: start its server, upload files, run a notebook's code
cells in a fresh kernel over the kernel websocket, and clean up (architecture stage 193).

Only the standard JupyterHub and Jupyter Server REST APIs and the kernel messaging protocol (v5.3,
JSON over the websocket) are used, so any hub the platform runs will do. The token is sent only to
the configured host, never in a URL, with redirects off, and never appears in a result or an error.
"""
from __future__ import annotations

import base64
import json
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
        return payload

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
                path = server.get("url") or f"/user/{quote(self.user)}/"
                self.server_url = self.url + "/" + path.lstrip("/")
                if not self.server_url.endswith("/"):
                    self.server_url += "/"
                return self.server_url
            if not started and not server.get("pending"):
                self.request("POST", f"{api}/server", body={}, ok=(201, 202, 400))
                started = True
            if time.monotonic() >= deadline:
                raise HubError(f"the account's server did not become ready within {int(timeout_s)} s")
            self._sleep(2)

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
        got = self.request("POST", f"{self.server_url}api/sessions",
                           body={"path": path, "name": path.rsplit("/", 1)[-1], "type": "notebook",
                                 "kernel": {"name": kernel}}, ok=(200, 201))
        return got["id"], got["kernel"]["id"]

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

    def connect(self, kernel_id: str) -> Any:
        parts = urlsplit(self.server_url)
        scheme = "wss" if parts.scheme == "https" else "ws"
        url = f"{scheme}://{parts.netloc}{parts.path}api/kernels/{quote(kernel_id)}/channels"
        if self._ws_connect is not None:
            return self._ws_connect(url, self._headers())
        from websockets.sync.client import connect

        try:
            return connect(url, additional_headers=self._headers(), max_size=64 * 2 ** 20,
                           open_timeout=30)
        except Exception as exc:  # noqa: BLE001
            raise HubError(f"the kernel's websocket could not be opened ({type(exc).__name__})") from None


def execute(ws: Any, code: str, session: str, timeout_s: float,
            clock: Callable[[], float] = time.monotonic) -> Dict[str, Any]:
    """Run one cell's code on an open kernel channel. ``{outputs, status, execution_count,
    timed_out}`` with outputs in nbformat's shape."""
    msg_id = uuid.uuid4().hex
    ws.send(json.dumps({
        "header": {"msg_id": msg_id, "username": "iguide-agent", "session": session,
                   "msg_type": "execute_request", "version": PROTOCOL,
                   "date": datetime.now(timezone.utc).isoformat()},
        "parent_header": {}, "metadata": {}, "channel": "shell", "buffers": [],
        "content": {"code": code, "silent": False, "store_history": True, "user_expressions": {},
                    "allow_stdin": False, "stop_on_error": True},
    }))
    outputs: List[Dict[str, Any]] = []
    status, count, replied, idle = "ok", None, False, False
    deadline = clock() + timeout_s
    while not (replied and idle):
        left = deadline - clock()
        if left <= 0:
            return {"outputs": outputs, "status": "error", "execution_count": count, "timed_out": True}
        try:
            raw = ws.recv(timeout=left)
        except TimeoutError:
            return {"outputs": outputs, "status": "error", "execution_count": count, "timed_out": True}
        msg = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
        if (msg.get("parent_header") or {}).get("msg_id") != msg_id:
            continue
        kind = (msg.get("header") or {}).get("msg_type") or msg.get("msg_type")
        content = msg.get("content") or {}
        if kind == "stream":
            if outputs and outputs[-1].get("output_type") == "stream" and outputs[-1]["name"] == content.get("name"):
                outputs[-1]["text"] += content.get("text", "")
            else:
                outputs.append({"output_type": "stream", "name": content.get("name", "stdout"),
                                "text": content.get("text", "")})
        elif kind in ("display_data", "update_display_data"):
            outputs.append({"output_type": "display_data", "data": content.get("data") or {},
                            "metadata": content.get("metadata") or {}})
        elif kind == "execute_result":
            count = content.get("execution_count", count)
            outputs.append({"output_type": "execute_result", "execution_count": count,
                            "data": content.get("data") or {}, "metadata": content.get("metadata") or {}})
        elif kind == "error":
            outputs.append({"output_type": "error", "ename": content.get("ename", ""),
                            "evalue": content.get("evalue", ""), "traceback": content.get("traceback") or []})
        elif kind == "clear_output":
            outputs.clear()
        elif kind == "execute_input":
            count = content.get("execution_count", count)
        elif kind == "execute_reply":
            replied = True
            status = content.get("status", "ok")
            count = content.get("execution_count", count)
        elif kind == "status" and content.get("execution_state") == "idle":
            idle = True
    for out in outputs:
        if out.get("output_type") == "stream":
            out["text"] = out["text"].splitlines(True)
    return {"outputs": outputs, "status": status, "execution_count": count, "timed_out": False}
