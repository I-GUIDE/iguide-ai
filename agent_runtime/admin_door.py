"""The door a try goes through (architecture stage 345).

A try runs an admin's change before anyone has reviewed it, so it holds no secret and, in a
container, has no network. What an agent needs from outside, it asks this process for, over a Unix
socket in the try's own folder::

    {door}/model/...     the model proxy, as the admin who started the try: their daily limit pays
    {door}/search/...    the search proxy: reads of the knowledge base, nothing else
    {door}/fetch/...     the fetch proxy: public data
    {door}/web/...       the same proxy: web search and page reads
    {door}/exec/...      the code execution service, held to the try's own work folder
    {door}/to/<NAME>/... one of the deployment's own services, by the variable that names it

and over a second socket, ``CONNECT`` to a public address on port 443, for what a tool calls itself
(Census, OpenStreetMap, USGS).

The first five are the gateway's own apps, so each applies the rules it applies to any agent. Where
the deployment runs one as a service, the request is passed on to it with the deployment's token.
The try cannot say who it is: each ``X-Iguide-*`` header it sends is dropped, the turn's id apart,
and the door's own are put in their place.
"""
from __future__ import annotations

import asyncio
import importlib
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple
from urllib.parse import quote, urlsplit

from agent_runtime import model_proxy

logger = logging.getLogger(__name__)

#: Services of the deployment a try may call as they are: they hold no secret and take no caller.
RELAYED = ("FLASK_EMBEDDING_URL", "RS_EMBED_URL", "MCP_SERVER_URL")
EXEC_ROOT_HEADER = "x-iguide-exec-root"
_OWN = b"x-iguide-"
_TURN = model_proxy.TURN_HEADER.lower().encode()
_HOP = frozenset({"connection", "content-length", "host", "keep-alive", "te", "trailer",
                  "transfer-encoding", "upgrade", "proxy-authorization", "proxy-connection"})


class _Service(NamedTuple):
    url: Optional[str]               # the variable naming the deployment's own service
    app: str                         # the module whose ``app`` does the same in this process
    token_header: str
    token: str                       # the variable holding the token that service asks for


_SERVICES: Dict[str, _Service] = {
    "model": _Service(model_proxy.PROXY_ENV, "gateway.model_proxy.server", model_proxy.TOKEN_HEADER,
                      model_proxy.TOKEN_ENV),
    "search": _Service(None, "gateway.search_proxy.server", "", ""),
    "fetch": _Service("AGENT_PUBLIC_FETCH_SERVICE_URL", "gateway.fetch_proxy.server",
                      model_proxy.TOKEN_HEADER, "AGENT_PUBLIC_FETCH_SERVICE_TOKEN"),
    "web": _Service("AGENT_WEB_SERVICE_URL", "gateway.fetch_proxy.server",
                    model_proxy.TOKEN_HEADER, "AGENT_PUBLIC_FETCH_SERVICE_TOKEN"),
    "exec": _Service("AGENT_CODE_EXEC_SERVICE_URL", "gateway.code_exec.server",
                     "x-iguide-exec-token", "AGENT_CODE_EXEC_SERVICE_TOKEN"),
}


def _service_url(name: str) -> str:
    """Where the deployment runs this service, or ``""`` when this process does its work itself."""
    if name == "model":
        return model_proxy.proxy_url() or ""
    variable = _SERVICES[name].url
    return (os.getenv(variable) or "").strip().rstrip("/") if variable else ""


async def _relay(base: str, scope: Dict[str, Any], receive: Any, send: Any) -> None:
    """Pass one request to ``base`` and its answer back as it comes."""
    import httpx
    from starlette.requests import Request
    from starlette.responses import JSONResponse, StreamingResponse

    request = Request(scope, receive)
    url = base + quote(scope["path"], safe="/:,;=@&+$!*'()~") \
        + (f"?{scope['query_string'].decode()}" if scope.get("query_string") else "")
    client = httpx.AsyncClient(timeout=httpx.Timeout(900.0, connect=15.0), trust_env=False)
    try:
        answer = await client.send(client.build_request(
            request.method, url, content=await request.body(),
            headers=[(k, v) for k, v in request.headers.items() if k not in _HOP]), stream=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        logger.info("a try's request to %s failed: %s", urlsplit(base).hostname, type(exc).__name__)
        await JSONResponse({"error": "that service did not answer"}, status_code=502)(scope, receive, send)
        return

    async def body():
        try:
            async for chunk in answer.aiter_raw():
                yield chunk
        finally:
            await answer.aclose()
            await client.aclose()

    await StreamingResponse(body(), status_code=answer.status_code,
                            headers={k: v for k, v in answer.headers.items() if k not in _HOP}
                            )(scope, receive, send)


def _app(owner: str, exec_root: str) -> Any:
    async def app(scope: Dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        name, _, rest = scope["path"].lstrip("/").partition("/")
        own: List[Tuple[str, str]] = []
        inner: Any = None
        if name == "to":
            variable, _, rest = rest.partition("/")
            where = urlsplit((os.getenv(variable) or "").strip()) if variable in RELAYED else None
            base = f"{where.scheme}://{where.netloc}" if where and where.netloc else None
        elif name in _SERVICES:
            service = _SERVICES[name]
            base = _service_url(name)
            own = [(model_proxy.USER_HEADER, owner), (EXEC_ROOT_HEADER, exec_root),
                   (service.token_header, (os.getenv(service.token) or "").strip())]
            if not base:
                inner = importlib.import_module(service.app).app
        else:
            base = None
        if base is None:
            from starlette.responses import JSONResponse

            await JSONResponse({"error": f"a try has no {name!r} to call"}, status_code=404)(scope, receive, send)
            return
        headers = [(k, v) for k, v in scope["headers"] if not k.startswith(_OWN) or k == _TURN]
        headers += [(k.lower().encode(), v.encode("latin-1", "replace")) for k, v in own if k and v]
        passed = {**scope, "path": f"/{rest}", "raw_path": f"/{rest}".encode(), "root_path": "",
                  "headers": headers}
        if inner is not None:
            await inner(passed, receive, send)
        else:
            await _relay(base, passed, receive, send)

    return app


# --- everything else on the public web -----------------------------------------------------------

async def _pump(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except OSError:
        pass
    finally:
        writer.close()


async def _connect(target: str) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """A connection to ``host:443``, if every address of the host is a public one. It is made to an
    address that was checked, so a name that resolves differently a moment later gains nothing."""
    from agent_runtime import public_data_tools

    host, _, port = target.rpartition(":")
    if port != "443":
        raise public_data_tools.Refused("a try reaches the public web over https only (port 443)")
    addresses = await asyncio.get_running_loop().run_in_executor(
        None, public_data_tools.resolve_public, host.strip("[]").lower())
    problem: Optional[Exception] = None
    for address in addresses:
        try:
            return await asyncio.wait_for(asyncio.open_connection(address, 443), 15)
        except (OSError, asyncio.TimeoutError) as exc:
            problem = exc
    raise ConnectionError(f"{host} did not answer ({type(problem).__name__})")


async def _tunnel(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    from agent_runtime import public_data_tools

    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 15)
        verb, _, rest = head.split(b"\r\n", 1)[0].decode("latin-1").partition(" ")
        if verb != "CONNECT":
            raise public_data_tools.Refused("a try reaches the public web over https only")
        up_reader, up_writer = await _connect(rest.partition(" ")[0])
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
        writer.close()                # not a request: the boot's own look at whether we are here
        return
    except (public_data_tools.Refused, OSError) as exc:
        refused = isinstance(exc, public_data_tools.Refused)
        text = str(exc).encode("utf-8", "replace")
        writer.write((b"HTTP/1.1 403 Forbidden" if refused else b"HTTP/1.1 502 Bad Gateway")
                     + b"\r\nContent-Type: text/plain\r\nConnection: close\r\nContent-Length: "
                     + str(len(text)).encode() + b"\r\n\r\n" + text)
        await writer.drain()
        writer.close()
        return
    writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
    await asyncio.gather(_pump(reader, up_writer), _pump(up_reader, writer))


# --- opening and closing one ---------------------------------------------------------------------

_LOCK = threading.Lock()
_LOOP: Optional[asyncio.AbstractEventLoop] = None


def _loop() -> asyncio.AbstractEventLoop:
    """One loop for every door, for good: the gateway's apps keep an HTTP client that belongs to the
    loop that first used it, and a loop per door left the second one a client of a closed loop."""
    global _LOOP
    with _LOCK:
        if _LOOP is None:
            _LOOP = asyncio.new_event_loop()
            threading.Thread(target=_LOOP.run_forever, name="admin-door", daemon=True).start()
        return _LOOP


class Door:
    """A try's two sockets, in ``folder``. ``exec_root`` is the try's work folder as the code
    execution service names it: relative to its own root."""

    def __init__(self, folder: Path, owner: str, exec_root: str):
        self.http = Path(folder) / "door.sock"
        self.net = Path(folder) / "net.sock"
        self._server: Any = None
        self._tunnels: Any = None
        asyncio.run_coroutine_threadsafe(self._open(owner, exec_root), _loop()).result(20)

    async def _open(self, owner: str, exec_root: str) -> None:
        import uvicorn

        self._server = uvicorn.Server(uvicorn.Config(
            _app(owner, exec_root), uds=str(self.http), log_level="warning", access_log=False,
            lifespan="off", timeout_graceful_shutdown=1))
        serving = asyncio.ensure_future(self._server.serve())
        while not self._server.started:
            if serving.done():
                serving.result()
                raise RuntimeError("the door did not open")
            await asyncio.sleep(0.01)
        self._tunnels = await asyncio.start_unix_server(_tunnel, path=str(self.net))
        os.chmod(self.net, 0o666)     # as uvicorn leaves its own; the folder is what keeps others out

    def close(self) -> None:
        self._server.should_exit = True
        _loop().call_soon_threadsafe(self._tunnels.close)


__all__ = ["Door", "EXEC_ROOT_HEADER", "RELAYED"]
