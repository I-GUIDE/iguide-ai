"""The model proxy: an OpenAI-compatible endpoint in front of OpenAI, NCSA Lumen, AnvilGPT and a
vLLM server (gateway G1).

Routes, each provider at its own base so the agent's clients need only a different base URL::

    POST /<provider>/v1/chat/completions   streamed or not, passed through unbuffered
    GET  /<provider>/v1/models[/<id>]      the provider's catalogue (and Lumen's coin rates)
    GET  /lumen/v1/usage                   Lumen's coin balance, for the failover
    GET  /v1/providers                     which providers this proxy holds a key for
    GET  /v1/calls?turn=&user=&day=&days=  the call records (records.py)
    GET  /health

For every chat call, in this order: the shared token (when ``AGENT_MODEL_PROXY_TOKEN`` is set),
the provider's key, the model rules (``policy.check``: the Lumen gate and the demo pin), the
turn's deadline, then the user's daily credit limit. The first that fails answers with an
OpenAI-shaped error whose ``type`` is ``gateway_refusal`` and whose ``message`` is written for the
user; the agent turns it into ``ModelProxyRefusal`` (``agent_runtime/model_proxy.py``). Refusals
use statuses the OpenAI client does not retry (400, 401, 402, 403), and also say
``x-should-retry: false``. An error from the provider itself is passed through unchanged.

A call that is allowed goes upstream with the provider's key in place of the placeholder. When its
usage is known (the response's ``usage``, or a streamed call's final usage chunk, which the proxy
asks for), it is priced, charged to the user's day, and recorded.

Streaming passes through as it arrives: each chunk read from the provider is written to the agent
before the next is read, and the usage is picked out of the same bytes on the way past. Nothing
waits for the end of the stream except the charge.

Why ours and not LiteLLM's proxy: docs/agent-architecture-changes.md, Stage G1.

Run it: ``python -m gateway.model_proxy`` (loopback, port 5056), then point the agent at it with
``AGENT_MODEL_PROXY_URL=http://127.0.0.1:5056``. Or, in local mode, set
``AGENT_MODEL_PROXY_URL=local`` and the agent starts it in its own process.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import socket
import threading
import time
from datetime import date
from typing import Any, AsyncIterator, Dict, Optional

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from agent_runtime.model_proxy import (PROVIDERS, REFUSAL_TYPE, TOKEN_ENV, TOKEN_HEADER,
                                       TURN_HEADER, USER_HEADER)
from gateway import turns
from gateway.model_proxy import meter, policy, records
from gateway.model_proxy.upstreams import configured, upstream

logger = logging.getLogger("gateway.model_proxy")

DEFAULT_PORT = 5056
UPSTREAM_TIMEOUT_ENV = "AGENT_MODEL_PROXY_UPSTREAM_TIMEOUT"

_clock = meter.TurnClock()


def _upstream_timeout() -> httpx.Timeout:
    raw = (os.getenv(UPSTREAM_TIMEOUT_ENV) or "").strip()
    try:
        read = float(raw) if raw else 900.0
    except ValueError:
        read = 900.0
    # The agent's own client holds the per-call deadline (llm_timeout); this only stops the
    # proxy holding a connection forever if the agent has gone away without closing it.
    return httpx.Timeout(read, connect=15.0)


_client_lock = threading.Lock()
_clients: Dict[int, httpx.AsyncClient] = {}


def _client() -> httpx.AsyncClient:
    """One pooled client per event loop thread (the in-process proxy and tests start their own)."""
    key = threading.get_ident()
    with _client_lock:
        c = _clients.get(key)
        if c is None or c.is_closed:
            c = _clients[key] = httpx.AsyncClient(timeout=_upstream_timeout(),
                                                  follow_redirects=False)
        return c


def refuse(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"message": message, "type": REFUSAL_TYPE, "code": code}},
                        status_code=status, headers={"x-should-retry": "false"})


def _token_ok(request: Request) -> bool:
    want = (os.getenv(TOKEN_ENV) or "").strip()
    if not want:
        return True
    got = request.headers.get(TOKEN_HEADER) or ""
    return hmac.compare_digest(want.encode(), got.encode())


def _upstream_headers(key: str) -> Dict[str, str]:
    # identity: the bytes passed through are the bytes parsed for usage, and nothing is held
    # back to be decompressed.
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
            "Accept-Encoding": "identity"}


def _base_record(provider: str, model: str, owner: Optional[str], turn: Optional[str],
                 stream: bool, attribution: str = "header") -> Dict[str, Any]:
    return {"provider": provider, "model": model, "user": records.user_key(owner),
            "turn": turn, "stream": stream, "attribution": attribution}


def _record_refusal(provider: str, model: str, owner: Optional[str], turn: Optional[str],
                    stream: bool, code: str, attribution: str = "header") -> None:
    records.append({**_base_record(provider, model, owner, turn, stream, attribution),
                    "outcome": "refused", "code": code})


def _finish(row: Dict[str, Any], provider: str, model: str, owner: Optional[str],
            usage: Optional[meter.Usage], started: float) -> Dict[str, Any]:
    cost = meter.price(provider, model, usage)
    totals = None
    try:
        totals = meter.charge(owner, cost)
    except Exception:  # noqa: BLE001 - a failed charge is logged; the call already happened
        logger.warning("model call not charged", exc_info=True)
    row.update({"ms": int((time.monotonic() - started) * 1000), **cost})
    if usage is not None and usage.present:
        row.update({"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
                    "cached_input_tokens": usage.cached_input_tokens,
                    "reasoning_tokens": usage.reasoning_tokens})
    else:
        row["usage"] = "absent"
    if totals is not None:
        row["credits_today"] = totals.get("credits")
    records.append(row)
    return row


async def _settle(row: Dict[str, Any], provider: str, model: str, owner: Optional[str],
                  usage: Optional[meter.Usage], started: float) -> None:
    """Price, charge and record a call OFF the event loop. Pricing a Lumen call can read Lumen's
    rate table, and in-process that request comes back to this same proxy: made on the loop, it
    would wait for itself until it timed out. Shielded, so a client that hangs up mid-stream does
    not cancel the charge for what it already received."""
    loop = asyncio.get_running_loop()
    await asyncio.shield(loop.run_in_executor(None, _finish, row, provider, model, owner, usage,
                                              started))


async def chat_completions(request: Request) -> Response:
    provider = request.path_params["provider"]
    started = time.monotonic()
    if not _token_ok(request):
        return refuse(401, "bad_token", "The model proxy did not accept this caller.")
    up = upstream(provider)
    if up is None:
        return refuse(404, "unknown_provider",
                      f"The model proxy fronts {', '.join(PROVIDERS)}; not {provider!r}.")
    try:
        body = json.loads(await request.body() or b"{}")
    except ValueError:
        return refuse(400, "bad_request", "The request body is not JSON.")
    if not isinstance(body, dict):
        return refuse(400, "bad_request", "The request body is not a JSON object.")
    model = str(body.get("model") or "")
    turn = request.headers.get(TURN_HEADER) or None
    # G3a: a turn the gateway's front relayed is attributed by the gateway's own sign-in
    # (gateway/turns.py); only a turn it did not relay falls back to the agent's header.
    relayed = turns.lookup(turn)
    owner = (relayed["user"] if relayed is not None
             else (request.headers.get(USER_HEADER) or None))
    attribution = "gateway" if relayed is not None else "header"
    stream = bool(body.get("stream"))
    if not up.configured:
        _record_refusal(provider, model, owner, turn, stream, "provider_not_configured",
                        attribution)
        return refuse(400, "provider_not_configured",
                      f"The model proxy holds no key for {provider} ({up.key_env} is unset on "
                      "the gateway). Pick another model.")
    verdict = policy.check(provider, model)
    if not verdict.allowed:
        _record_refusal(provider, model, owner, turn, stream, verdict.code, attribution)
        return refuse(403, verdict.code, verdict.message)
    late = _clock.past_deadline(turn)
    if late:
        _record_refusal(provider, model, owner, turn, stream, "turn_deadline", attribution)
        return refuse(403, "turn_deadline", late)
    limited = meter.over_limit(owner)
    if limited:
        _record_refusal(provider, model, owner, turn, stream, "daily_limit", attribution)
        return refuse(402, "daily_limit", str(limited.get("error")))

    send, effort = policy.prepare_body(provider, body)
    row = {**_base_record(provider, model, owner, turn, stream, attribution), "effort": effort}
    url = f"{up.base_url}/chat/completions"
    data = json.dumps(send).encode("utf-8")
    client = _client()
    if not stream:
        try:
            r = await client.post(url, content=data, headers=_upstream_headers(up.key or ""))
        except httpx.HTTPError as exc:
            await _settle({**row, "outcome": "upstream_unreachable",
                           "error": type(exc).__name__}, provider, model, owner, None, started)
            return refuse(502, "upstream_unreachable",
                          f"The model proxy could not reach {provider}: {type(exc).__name__}.")
        usage = None
        if r.status_code < 400:
            try:
                usage = meter.usage_from(r.json())
            except ValueError:
                usage = None
        await _settle({**row, "status": r.status_code,
                       "outcome": "ok" if r.status_code < 400 else "upstream_error"},
                      provider, model, owner, usage, started)
        return Response(r.content, status_code=r.status_code,
                        media_type=r.headers.get("content-type", "application/json"))

    req = client.build_request("POST", url, content=data, headers=_upstream_headers(up.key or ""))
    try:
        r = await client.send(req, stream=True)
    except httpx.HTTPError as exc:
        await _settle({**row, "outcome": "upstream_unreachable", "error": type(exc).__name__},
                      provider, model, owner, None, started)
        return refuse(502, "upstream_unreachable",
                      f"The model proxy could not reach {provider}: {type(exc).__name__}.")
    if r.status_code >= 400:
        content = await r.aread()
        await r.aclose()
        await _settle({**row, "status": r.status_code, "outcome": "upstream_error"},
                      provider, model, owner, None, started)
        return Response(content, status_code=r.status_code,
                        media_type=r.headers.get("content-type", "application/json"))

    async def relay() -> AsyncIterator[bytes]:
        pending = b""
        usage: Optional[meter.Usage] = None
        outcome = "client_closed"
        try:
            async for chunk in r.aiter_raw():
                yield chunk
                pending += chunk
                *lines, pending = pending.split(b"\n")
                for line in lines:
                    if line.startswith(b"data:") and b'"usage"' in line:
                        try:
                            found = meter.usage_from(json.loads(line[5:].strip()))
                        except ValueError:
                            found = None
                        if found is not None:
                            usage = found
            outcome = "ok"
        finally:
            await r.aclose()
            await _settle({**row, "status": r.status_code, "outcome": outcome},
                          provider, model, owner, usage, started)

    return StreamingResponse(relay(), status_code=r.status_code,
                             media_type=r.headers.get("content-type", "text/event-stream"),
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def passthrough_get(request: Request) -> Response:
    """The provider's own GET routes the agent reads: the model list, and Lumen's balance."""
    provider = request.path_params["provider"]
    path = request.path_params["path"]
    if not _token_ok(request):
        return refuse(401, "bad_token", "The model proxy did not accept this caller.")
    up = upstream(provider)
    allowed = (path == "models" or (path.startswith("models/") and path.count("/") == 1
                                    and ".." not in path)
               or (provider == "lumen" and path == "usage"))
    if up is None or not allowed:
        return refuse(404, "not_found", f"No route {provider}/v1/{path} on the model proxy.")
    if not up.configured:
        return refuse(400, "provider_not_configured",
                      f"The model proxy holds no key for {provider} ({up.key_env}).")
    try:
        r = await _client().get(f"{up.base_url}/{path}", headers=_upstream_headers(up.key or ""))
    except httpx.HTTPError as exc:
        return refuse(502, "upstream_unreachable",
                      f"The model proxy could not reach {provider}: {type(exc).__name__}.")
    return Response(r.content, status_code=r.status_code,
                    media_type=r.headers.get("content-type", "application/json"))


async def providers(request: Request) -> Response:
    if not _token_ok(request):
        return refuse(401, "bad_token", "The model proxy did not accept this caller.")
    return JSONResponse({"providers": configured()})


async def calls(request: Request) -> Response:
    if not _token_ok(request):
        return refuse(401, "bad_token", "The model proxy did not accept this caller.")
    q = request.query_params
    try:
        day = date.fromisoformat(q["day"]) if q.get("day") else None
        days = int(q.get("days") or 1)
        limit = int(q.get("limit") or 1000)
    except ValueError:
        return refuse(400, "bad_request", "day is YYYY-MM-DD; days and limit are integers.")
    return JSONResponse({"calls": records.read_calls(turn=q.get("turn"), user=q.get("user"),
                                                     day=day, days=days, limit=limit)})


async def health(request: Request) -> Response:
    return JSONResponse({"ok": True})


app = Starlette(routes=[
    Route("/{provider}/v1/chat/completions", chat_completions, methods=["POST"]),
    Route("/{provider}/v1/{path:path}", passthrough_get, methods=["GET"]),
    Route("/v1/providers", providers, methods=["GET"]),
    Route("/v1/calls", calls, methods=["GET"]),
    Route("/health", health, methods=["GET"]),
])


def start_in_thread(host: str = "127.0.0.1", port: int = 0) -> str:
    """Serve the proxy from a daemon thread of this process and return its base URL.

    For ``AGENT_MODEL_PROXY_URL=local`` and the tests. The socket is bound before the thread
    starts, so the URL is valid as soon as this returns."""
    import uvicorn

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.listen(128)
    bound = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False,
                                           lifespan="off"))
    ready = threading.Event()
    failed: list = []

    def run() -> None:
        import asyncio

        async def serve() -> None:
            task = asyncio.ensure_future(server.serve(sockets=[sock]))
            while not server.started and not task.done():
                await asyncio.sleep(0.01)
            ready.set()
            await task

        try:
            asyncio.run(serve())
        except BaseException as exc:  # noqa: BLE001 - reported to the caller below
            failed.append(exc)
            ready.set()

    threading.Thread(target=run, name="model-proxy", daemon=True).start()
    ready.wait(10)
    if failed or not server.started:
        raise RuntimeError(f"the in-process model proxy did not start: {failed[:1] or 'timeout'}")
    return f"http://{host}:{bound}"


def main(argv: Optional[list] = None) -> None:
    import argparse

    import uvicorn

    from agent_runtime.executor_factory import load_env

    load_env()
    parser = argparse.ArgumentParser(prog="python -m gateway.model_proxy",
                                     description="The gateway's model proxy (G1).")
    parser.add_argument("--host", default=os.getenv("MODEL_PROXY_HOST") or "127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.getenv("MODEL_PROXY_PORT")
                                                        or DEFAULT_PORT))
    args = parser.parse_args(argv)
    logging.basicConfig(level=os.getenv("LOG_LEVEL") or "INFO")
    keys = configured()
    logger.info("model proxy on %s:%s; keys held for: %s; turn deadline %s s", args.host,
                args.port, ", ".join(p for p, ok in keys.items() if ok) or "none",
                meter.deadline_seconds() or "off")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", access_log=False,
                lifespan="off")


__all__ = ["app", "start_in_thread", "main", "refuse"]
