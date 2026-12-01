"""The search proxy (gateway G3d): the agent's knowledge-base reads, with the cluster's
credentials held here and not in the agent.

The agent's OpenSearch clients are pointed at this proxy (``OPENSEARCH_NODE``) with no username
or password. Each request is checked by ``policy.refusal`` (read-only, knowledge-base indices only,
never the conversation store) and then sent to the search tier's cluster
(``platform_endpoints.search_cluster``) with that cluster's credentials added here. The agent's
process then holds no OpenSearch credential at all.

A refused request is answered 403 with an OpenSearch-shaped error naming the reason, so the
client's exception says what was refused instead of looking like an outage.

It has no caller token: the agent's OpenSearch clients cannot send one without a credential in
the agent's environment, which is what this proxy removes. So, like every gateway service, it must
have no published port. What a caller on the internal network can do through it is what
``policy`` allows: read the knowledge base.

Run it: ``python -m gateway.search_proxy`` (loopback, port 5058).
"""
from __future__ import annotations

import logging
import os
from typing import Optional

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from gateway.search_proxy import policy

logger = logging.getLogger("gateway.search_proxy")

DEFAULT_PORT = 5058
# The largest body sent upstream: a kNN query carries one embedding, far below this.
MAX_BODY = 4 * 1024 * 1024
_FORWARD_REQUEST = {"content-type", "accept"}
_FORWARD_RESPONSE = {"content-type", "warning"}

_client: Optional[httpx.AsyncClient] = None


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        # verify=False as the agent's own clients have it (the cluster's certificate is
        # self-signed); trust_env=False so no proxy setting or .netrc supplies a credential.
        _client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=15.0), verify=False,
                                    trust_env=False)
    return _client


def upstream():
    """``(node, username, password)`` of the search tier's cluster."""
    from agent_runtime.platform_endpoints import search_cluster

    return search_cluster()


def _refuse(status: int, kind: str, reason: str) -> JSONResponse:
    return JSONResponse({"error": {"type": kind, "reason": reason,
                                   "root_cause": [{"type": kind, "reason": reason}]},
                         "status": status}, status_code=status)


async def health(request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


async def handle(request: Request) -> Response:
    path = request.url.path
    why = policy.refusal(request.method, path)
    if why:
        logger.info("refused %s %s: %s", request.method, path, why)
        return _refuse(403, "gateway_refusal", f"The search proxy refused this request: {why}.")
    body = await request.body()
    if len(body) > MAX_BODY:
        return _refuse(413, "gateway_refusal", "The search proxy refused this request: too large.")
    if "_search" in path and "/scroll" not in path:
        why = policy.body_refusal(body)
        if why:
            logger.info("refused %s %s: %s", request.method, path, why)
            return _refuse(403, "gateway_refusal",
                           f"The search proxy refused this request: {why}.")
    try:
        node, user, pwd = upstream()
    except Exception as exc:  # noqa: BLE001 - a bad SEARCH_TIER raises by design
        logger.error("search cluster not configured: %s", exc)
        return _refuse(502, "gateway_error", "The search cluster is not configured.")
    if not node:
        return _refuse(502, "gateway_error", "The search cluster is not configured.")
    headers = {k: v for k, v in request.headers.items() if k.lower() in _FORWARD_REQUEST}
    try:
        resp = await _http().request(
            request.method, node.rstrip("/") + path, params=request.query_params, content=body,
            headers=headers, auth=(user, pwd) if (user or pwd) else None)
    except httpx.HTTPError as exc:
        logger.warning("search cluster unreachable: %s", type(exc).__name__)
        return _refuse(502, "gateway_error", "The search cluster did not answer.")
    return Response(resp.content, status_code=resp.status_code,
                    headers={k: v for k, v in resp.headers.items()
                             if k.lower() in _FORWARD_RESPONSE})


_METHODS = ["GET", "POST", "HEAD", "PUT", "DELETE", "PATCH"]
app = Starlette(routes=[
    Route("/health", health, methods=["GET"]),
    Route("/", handle, methods=_METHODS),
    Route("/{path:path}", handle, methods=_METHODS),
])


def main(argv: Optional[list] = None) -> None:
    import argparse

    import uvicorn

    from agent_runtime.executor_factory import load_env

    load_env()
    parser = argparse.ArgumentParser(prog="python -m gateway.search_proxy",
                                     description="The gateway's search proxy (G3d).")
    parser.add_argument("--host", default=os.getenv("SEARCH_PROXY_HOST") or "127.0.0.1")
    parser.add_argument("--port", type=int,
                        default=int(os.getenv("SEARCH_PROXY_PORT") or DEFAULT_PORT))
    args = parser.parse_args(argv)
    logging.basicConfig(level=os.getenv("LOG_LEVEL") or "INFO")
    logger.info("search proxy on %s:%s, serving indices %s", args.host, args.port,
                ", ".join(policy.allowed_patterns()))
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


__all__ = ["app", "main", "upstream"]
