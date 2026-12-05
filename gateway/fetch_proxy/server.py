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

Since stage 290 it also makes the agent's web searches and page reads when the agent sets
``AGENT_WEB_SERVICE_URL``: ``POST /v1/web/search`` runs one provider, ``POST /v1/web/fetch`` reads
one page with ``web_fetch``'s guard from this process's settings. Each row says its ``kind``:
``public_data``, ``web_page`` or ``web_search``.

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


def _claim(turn: Optional[str], kind: str = "public_data", limit: Optional[int] = None) -> bool:
    """Count one request of a kind against its turn; False once the turn has had its share."""
    if not turn:
        return True
    key = f"{kind}:{turn}"
    with _counts_lock:
        n = _counts.pop(key, 0)
        _counts[key] = n + 1
        while len(_counts) > _TURNS_KEPT:
            _counts.popitem(last=False)
        return n < (_per_turn() if limit is None else limit)


def _open(url: str, hosts: Any) -> Any:
    """``public_data_tools.open_checked`` with the real resolver and session (tests replace this)."""
    return pdt.open_checked(url, hosts)


def _open_page(url: str) -> Any:
    """A web page as ``web_fetch`` reads one: its guard from this process's environment, every
    redirect re-checked, the connected peer checked. Returns ``(response, final_url)``; refuses
    with ``web_fetch.BlockedURL`` (tests replace this)."""
    from rag_pipeline.search import web_fetch

    web_fetch.validate_url(url)
    return web_fetch._http_get(url, web_fetch.fetch_session())


def _providers() -> Dict[str, Any]:
    """The search providers, as ``web.run_web_search`` knows them (tests replace this)."""
    from rag_pipeline.search import web

    return dict(web._PROVIDERS)


def _token_ok(request: Request) -> bool:
    want = (os.getenv(pdt.SERVICE_TOKEN_ENV) or "").strip()
    return not want or hmac.compare_digest(request.headers.get(model_proxy.TOKEN_HEADER, ""), want)


def _refuse(status: int, why: str, row: Dict[str, Any]) -> JSONResponse:
    records.append({**row, "refused": why})
    logger.info("refused %s: %s", row.get("url"), why)
    return JSONResponse({"error": why}, status_code=status, headers={pdt.REFUSED_HEADER: "1"})


def _who(request: Request) -> Dict[str, Any]:
    """The row's user digest, turn and attribution: a turn the front relayed is charged to the user
    it signed in (``gateway/turns.py``), any other to the agent's header (stage 286)."""
    turn = request.headers.get(model_proxy.TURN_HEADER) or None
    relayed = turns.lookup(turn)
    user = relayed["user"] if relayed is not None else (request.headers.get(model_proxy.USER_HEADER) or None)
    return {"user": records.user_key(user), "turn": turn,
            "attribution": "gateway" if relayed is not None else "header"}


async def _url_of(request: Request) -> str:
    try:
        return str((await request.json()).get("url") or "")
    except Exception:  # noqa: BLE001
        return ""


async def health(request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


async def fetch(request: Request) -> Response:
    turn = request.headers.get(model_proxy.TURN_HEADER) or None
    row: Dict[str, Any] = {"kind": "public_data", **_who(request)}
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
           deadline_s: Optional[float] = None, truncate: bool = False) -> Iterator[bytes]:
    """The upstream body, passed on chunk by chunk, with the fetch recorded once.

    The row is written BEFORE the last chunk is passed on, one chunk held back to know which is
    last (stage 289). Written after it, as it was, a caller holding a Content-Length was done at the
    last byte and could read the record before it existed. A body over the cap or the deadline ends
    the stream with an error, recorded as refused: the agent's read fails, never a quiet truncation.
    With ``truncate`` (a web page, stage 290) the body stops at the cap instead, as the agent's own
    read of a page does, and the row says ``truncated``.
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
            if truncate and size + len(chunk) >= cap:
                chunk = chunk[:cap - size]
                size += len(chunk)
                row = {**row, "truncated": True}
                record()
                if held is not None:
                    yield held
                if chunk:
                    yield chunk
                return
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


async def web_fetch_page(request: Request) -> Response:
    """One web page for ``web_fetch`` (stage 290): its guard, from this process's settings, the
    turn's page-read cap, and the body passed on up to ``AGENT_WEB_MAX_BYTES`` (truncated there, as
    the agent truncates), recorded as ``kind: web_page``."""
    from rag_pipeline.search import web_fetch
    from rag_pipeline.search import web_utils as WU

    row: Dict[str, Any] = {"kind": "web_page", **_who(request)}
    if not _token_ok(request):
        return _refuse(403, "the fetch proxy refused the caller", row)
    row["url"] = url = await _url_of(request)
    if not url:
        return _refuse(400, "no url", row)
    if not _claim(row["turn"], "web_page", WU.max_fetches_per_turn()):
        return _refuse(429, f"at most {WU.max_fetches_per_turn()} page reads per turn; answer from "
                            "the pages already read", row)
    started = time.monotonic()
    try:
        resp, final = await run_in_threadpool(_open_page, url)
    except web_fetch.BlockedURL as exc:
        return _refuse(403, str(exc), row)
    except Exception as exc:  # noqa: BLE001 - an unreachable host is an answer, not a crash
        return _refuse(502, f"could not fetch page: {type(exc).__name__}", row)
    from urllib.parse import urlsplit

    row.update(final=final, host=(urlsplit(final).hostname or ""), status=resp.status_code)
    headers = {pdt.FINAL_URL_HEADER: final}
    if resp.headers.get("Content-Type"):
        headers["Content-Type"] = resp.headers["Content-Type"]
    return StreamingResponse(_relay(resp, row, WU.fetch_max_bytes(), started, truncate=True,
                                    deadline_s=WU.web_timeout() + 30),
                             status_code=resp.status_code, headers=headers)


async def web_search(request: Request) -> JSONResponse:
    """One provider's search for ``web.run_web_search`` (stage 290), recorded as ``kind:
    web_search`` with the URLs it returned. A provider's failure is passed back with its HTTP status
    when it had one, so the agent's chain rests that provider as it would have."""
    from rag_pipeline.search import web_utils as WU

    row: Dict[str, Any] = {"kind": "web_search", **_who(request)}
    if not _token_ok(request):
        return _refuse(403, "the fetch proxy refused the caller", row)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    provider = str(body.get("provider") or "duckduckgo").lower()
    query = str(body.get("query") or "")
    row.update(provider=provider, query=query[:300])
    search = _providers().get(provider)
    if search is None or not query:
        return _refuse(400, f"unknown provider {provider!r}" if search is None else "no query", row)
    if not _claim(row["turn"], "web_search", WU.max_searches_per_turn()):
        return _refuse(429, f"at most {WU.max_searches_per_turn()} web searches per turn; answer from "
                            "the results already found", row)
    try:
        limit = max(1, min(int(body.get("limit") or 6), 10))
        days = body.get("recency_days")
        hits = await run_in_threadpool(lambda: search(query, limit=limit,
                                                      recency_days=int(days) if days else None) or [])
    except Exception as exc:  # noqa: BLE001
        status = getattr(exc, "status", None)
        records.append({**row, "refused": str(exc)[:300], **({"provider_status": status} if status else {})})
        return JSONResponse({"error": str(exc)[:300], **({"status": status} if isinstance(status, int) else {})},
                            status_code=502)
    out = [{"url": h.url, "title": h.title, "snippet": h.snippet, "provider": h.provider,
            "published": h.published, "rank": h.rank} for h in hits]
    records.append({**row, "status": 200, "results": len(out), "urls": [h["url"] for h in out]})
    return JSONResponse({"hits": out})


async def fetches(request: Request) -> JSONResponse:
    if not _token_ok(request):
        return JSONResponse({"error": "the fetch proxy refused the caller"}, status_code=403)
    q = request.query_params
    return JSONResponse({"fetches": records.read_fetches(turn=q.get("turn") or None, user=q.get("user") or None,
                                                         days=int(q.get("days") or 1))})


app = Starlette(routes=[
    Route("/health", health, methods=["GET"]),
    Route("/v1/fetch", fetch, methods=["POST"]),
    Route("/v1/web/fetch", web_fetch_page, methods=["POST"]),
    Route("/v1/web/search", web_search, methods=["POST"]),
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
