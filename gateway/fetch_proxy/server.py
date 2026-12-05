"""The fetch proxy (gateway, stage 284): ``fetch_public_data``'s downloads, made and recorded by the
gateway instead of the agent's process.

With ``AGENT_PUBLIC_FETCH_SERVICE_URL`` set on the agent, ``public_data_tools.fetch`` asks this
service for each URL (``POST /v1/fetch {"url": ...}``) and saves what comes back, as it saved what
it fetched itself before. The service applies the same gate, from its OWN settings, not the
agent's word: HTTPS GET to a host on ``AGENT_PUBLIC_FETCH_HOSTS`` (or the default list), every
address public, redirects re-checked hop by hop (``public_data_tools.open_checked``, the function
the agent used), at most ``AGENT_PUBLIC_FETCH_MAX_MB`` per file and ``AGENT_PUBLIC_FETCH_PER_TURN``
per turn. It answers with the final response's status, type and body, and the final URL in
``X-Fetch-Final-Url``. A refusal of its own carries ``X-Fetch-Refused`` and says why.

Every fetch, refused or not, is a line in ``records`` (``<file store>/public_fetches/``): the
user's digest, the turn, the URL asked for and the one answered, the status and the bytes. That is
the gateway's record of what a turn fetched, which the agent's own account of itself is not.

Attribution: a turn the gateway's front relayed is charged to the user the front signed in
(``gateway/turns.py``), as at the model proxy (stage 286). Only a turn it did not relay falls back
to the agent's ``X-Iguide-User`` header; each row says which (``attribution``). The turn id is the
agent's ``X-Iguide-Turn``. So the service must have no published port, and
``AGENT_PUBLIC_FETCH_SERVICE_TOKEN`` adds a shared token.

Run it: ``python -m gateway.fetch_proxy`` (loopback, port 5059).
"""
from __future__ import annotations

import collections
import hmac
import logging
import os
import threading
import time
from typing import Any, Dict, Iterator, Optional

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from agent_runtime import model_proxy
from agent_runtime import public_data_tools as pdt
from gateway import turns
from gateway.fetch_proxy import records

logger = logging.getLogger("gateway.fetch_proxy")

DEFAULT_PORT = 5059
_TURNS_KEPT = 10_000

_counts: "collections.OrderedDict[str, int]" = collections.OrderedDict()
_counts_lock = threading.Lock()


def _per_turn() -> int:
    return pdt._int_env("AGENT_PUBLIC_FETCH_PER_TURN", 10)


def _cap() -> int:
    return pdt._int_env("AGENT_PUBLIC_FETCH_MAX_MB", 50) * 1024 * 1024


def _claim(turn: Optional[str]) -> bool:
    """Count one fetch against its turn; False once the turn has had its share."""
    if not turn:
        return True
    with _counts_lock:
        n = _counts.pop(turn, 0)
        _counts[turn] = n + 1
        while len(_counts) > _TURNS_KEPT:
            _counts.popitem(last=False)
        return n < _per_turn()


def _open(url: str, hosts: Any) -> Any:
    """``public_data_tools.open_checked`` with the real resolver and session (tests replace this)."""
    return pdt.open_checked(url, hosts)


def _token_ok(request: Request) -> bool:
    want = (os.getenv(pdt.SERVICE_TOKEN_ENV) or "").strip()
    return not want or hmac.compare_digest(request.headers.get(model_proxy.TOKEN_HEADER, ""), want)


def _refuse(status: int, why: str, row: Dict[str, Any]) -> JSONResponse:
    records.append({**row, "refused": why})
    logger.info("refused %s: %s", row.get("url"), why)
    return JSONResponse({"error": why}, status_code=status, headers={pdt.REFUSED_HEADER: "1"})


async def health(request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


async def fetch(request: Request) -> Response:
    turn = request.headers.get(model_proxy.TURN_HEADER) or None
    relayed = turns.lookup(turn)
    user = relayed["user"] if relayed is not None else (request.headers.get(model_proxy.USER_HEADER) or None)
    row: Dict[str, Any] = {"user": records.user_key(user), "turn": turn,
                           "attribution": "gateway" if relayed is not None else "header"}
    if not _token_ok(request):
        return _refuse(403, "the fetch proxy refused the caller", row)
    try:
        url = str((await request.json()).get("url") or "")
    except Exception:  # noqa: BLE001
        url = ""
    row["url"] = url
    if not url:
        return _refuse(400, "no url", row)
    if not _claim(turn):
        return _refuse(429, f"at most {_per_turn()} fetches per turn; work with the files already fetched", row)
    started = time.monotonic()
    try:
        resp, final, host = await run_in_threadpool(_open, url, pdt.allowed_hosts())
    except pdt.Refused as exc:
        return _refuse(403, str(exc), row)
    except Exception as exc:  # noqa: BLE001 - an unreachable host is an answer, not a crash
        return _refuse(502, f"the request failed: {type(exc).__name__}", row)
    row.update(final=final, host=host, status=resp.status_code)
    cap = _cap()
    declared = resp.headers.get("Content-Length")
    if resp.status_code == 200 and declared and declared.isdigit() and int(declared) > cap:
        resp.close()
        return _refuse(403, f"the file is {int(declared) / 1e6:.1f} MB, over the {cap / 1e6:.0f} MB "
                            "limit; ask the service for less (a smaller area, fewer fields, a page)", row)
    headers = {pdt.FINAL_URL_HEADER: final}
    for name in ("Content-Type", "Content-Length"):
        if resp.headers.get(name):
            headers[name] = resp.headers[name]

    return StreamingResponse(_relay(resp, row, cap, started), status_code=resp.status_code, headers=headers)


def _relay(resp: Any, row: Dict[str, Any], cap: int, started: float, *, clock=time.monotonic,
           deadline_s: Optional[float] = None) -> Iterator[bytes]:
    """The upstream body, passed on chunk by chunk, with the fetch recorded once.

    The row is written BEFORE the last chunk is passed on, one chunk held back to know which is
    last (stage 289). Written after it, as it was, a caller holding a Content-Length was done at the
    last byte and could read the record before it existed. A body over the cap or the deadline ends
    the stream with an error, recorded as refused: the agent's read fails, never a quiet truncation.
    """
    deadline = pdt._DEADLINE_S if deadline_s is None else deadline_s
    size, why, held, recorded = 0, None, None, False

    def record() -> None:
        nonlocal recorded
        if not recorded:
            recorded = True
            records.append({**row, "bytes": size, "ms": int((clock() - started) * 1000),
                            **({"refused": why} if why else {})})

    try:
        for chunk in resp.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            size += len(chunk)
            if size > cap:
                why = f"over the {cap / 1e6:.0f} MB limit"
            elif clock() - started > deadline:
                why = f"longer than {deadline} s"
            if why:
                record()
                raise RuntimeError(why)
            if held is not None:
                yield held
            held = chunk
        record()
        if held is not None:
            yield held
    finally:
        resp.close()
        record()                      # a client gone mid-stream: what was read from upstream so far


async def fetches(request: Request) -> JSONResponse:
    if not _token_ok(request):
        return JSONResponse({"error": "the fetch proxy refused the caller"}, status_code=403)
    q = request.query_params
    return JSONResponse({"fetches": records.read_fetches(turn=q.get("turn") or None, user=q.get("user") or None,
                                                         days=int(q.get("days") or 1))})


app = Starlette(routes=[
    Route("/health", health, methods=["GET"]),
    Route("/v1/fetch", fetch, methods=["POST"]),
    Route("/v1/fetches", fetches, methods=["GET"]),
])


def main(argv: Optional[list] = None) -> None:
    import argparse

    import uvicorn

    from agent_runtime.executor_factory import load_env

    load_env()
    parser = argparse.ArgumentParser(prog="python -m gateway.fetch_proxy",
                                     description="The gateway's fetch proxy (stage 284).")
    parser.add_argument("--host", default=os.getenv("FETCH_PROXY_HOST") or "127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.getenv("FETCH_PROXY_PORT") or DEFAULT_PORT))
    args = parser.parse_args(argv)
    logging.basicConfig(level=os.getenv("LOG_LEVEL") or "INFO")
    logger.info("fetch proxy on %s:%s, hosts %s", args.host, args.port, ", ".join(pdt.allowed_hosts()))
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


__all__ = ["app", "main"]
