"""The agent's internal API, called by the gateway only (gateway G3a).

Present only when ``AGENT_GATEWAY_TOKEN`` is set. Unset (the default), the blueprint registers no
route, and the agent serves every public route itself, exactly as before.

``POST /internal/agent/chat/stream`` is ``/agent/chat/stream`` with the caller already decided. The
gateway has checked the platform login and the API key, and has refused an over-limit user. It has
also decided the edge-only switches: ``chatOnly`` (keys and source addresses are visible only
there), ``createMode`` (kept only from a signed-in user's own request) and ``mapState`` (cleaned,
and dropped on a chat-only turn). It sends the principal it resolved in ``X-Iguide-Principal``:
``{"id": ..., "role": ...}``, or ``null`` for a service-key or anonymous caller.

This route then runs the agent's own stream view unchanged, so the SSE stream is byte-for-byte what
``/agent/chat/stream`` produces. While the view establishes the caller, ``forwarded_caller()``
returns the gateway's principal, and ``api.server._require_user`` and
``_require_agent_chat_api_key`` take it instead of verifying a token themselves.

**Why the agent may believe the header:** the request must carry ``AGENT_GATEWAY_TOKEN``, which
only the gateway holds besides the agent. A wrong or missing token is answered 404, the same as a
route that does not exist, so the route cannot be probed. The agent's port is published on
loopback only, and in compose only the gateway is meant to call this route.

**G3b, history pushed in.** When the gateway answers storage, the body also carries
``gatewayMemory``: ``{memoryId, history, loadError}``, the conversation the gateway loaded after its
own ownership check. The service reads the history from there instead of the store
(``agent_runtime/pushed_memory.py``), and leaves the two writes it would have made. They come back to
the gateway as the stream's last event, ``gateway_turn_record``, which the gateway writes and never
relays. Without ``gatewayMemory`` the agent reads and writes the store itself, as before. Only this
route reads the key; the public route ignores it, and the gateway strips a client's own copy.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator, Optional

from flask import Blueprint, Response, abort, request

from agent_runtime import pushed_memory

logger = logging.getLogger(__name__)

TOKEN_ENV = "AGENT_GATEWAY_TOKEN"
TOKEN_HEADER = "X-Iguide-Gateway-Token"
PRINCIPAL_HEADER = "X-Iguide-Principal"
# G3b: the history the gateway loaded, in the turn's body, and the record it takes back.
MEMORY_KEY = "gatewayMemory"
RECORD_EVENT = "gateway_turn_record"


@dataclass(frozen=True)
class ForwardedCaller:
    """The caller as the gateway decided it. ``user`` is None for a service-key or anonymous
    caller, which is what ``_require_user`` returns for those today."""
    user: Any


_FORWARDED: ContextVar[Optional[ForwardedCaller]] = ContextVar("gateway_forwarded_caller",
                                                               default=None)


def enabled() -> bool:
    return bool((os.getenv(TOKEN_ENV) or "").strip())


def forwarded_caller() -> Optional[ForwardedCaller]:
    """The gateway's principal while an internal route establishes its caller, else None."""
    return _FORWARDED.get()


def _token_ok() -> bool:
    want = (os.getenv(TOKEN_ENV) or "").strip()
    got = (request.headers.get(TOKEN_HEADER) or "").strip()
    return bool(want) and hmac.compare_digest(want.encode(), got.encode())


def parse_principal(raw: Optional[str]) -> Any:
    """A ``User`` from the header, or None. A malformed header is refused, never read as
    anonymous: an unparseable principal is a gateway bug, not a caller with no identity."""
    from agent_runtime import identity

    text = (raw or "").strip()
    if text in ("", "null"):
        return None
    data = json.loads(text)
    if not isinstance(data, dict) or not str(data.get("id") or "").strip():
        raise ValueError("principal must be null or {id, role}")
    role = data.get("role")
    if isinstance(role, bool) or not isinstance(role, int):
        raise ValueError("principal role must be an integer")
    return identity.User(id=str(data["id"]), role=role)


def make_blueprint(stream_view: Callable[[], Response]) -> Blueprint:
    """``stream_view`` is ``api.server.agent_chat_stream``, passed in to avoid a circular import."""
    bp = Blueprint("gateway_internal", __name__)
    if not enabled():
        return bp

    @bp.route("/internal/agent/chat/stream", methods=["POST"])
    def internal_chat_stream():
        if not _token_ok():
            abort(404)
        try:
            user = parse_principal(request.headers.get(PRINCIPAL_HEADER))
        except (ValueError, TypeError) as exc:
            logger.error("gateway sent an unreadable principal: %s", exc)
            abort(400)
        try:
            pushed = pushed_memory.from_envelope(
                (request.get_json(silent=True) or {}).get(MEMORY_KEY))
        except ValueError as exc:
            logger.error("gateway sent unreadable history: %s", exc)
            abort(400)
        token = _FORWARDED.set(ForwardedCaller(user))
        try:
            # The view decides everything before it returns its streaming response; the caller
            # is captured then, so the variable is needed only for the duration of this call.
            response = stream_view()
        finally:
            _FORWARDED.reset(token)
        if pushed is not None:
            response.response = _with_turn_record(response.response, pushed)
        return response

    return bp


def _with_turn_record(inner: Iterable[Any], pushed: "pushed_memory.PushedTurn") -> Iterator[Any]:
    """The view's stream with the gateway's history in reach of the service, and the turn's record
    appended as the last event (``gateway_turn_record``) for the gateway to write and drop.

    The history must be set while the stream RUNS, not while the view returns: the service reads
    it from inside the generator, which the server iterates after this route has returned."""
    token = pushed_memory.push(pushed)
    try:
        for chunk in inner:
            yield chunk
    finally:
        try:
            pushed_memory.reset(token)
        except ValueError:
            pass                    # closed from another context (a dropped client, at GC)
        close = getattr(inner, "close", None)
        if callable(close):
            close()
    record = pushed.record()
    if record is not None:
        yield ("event: " + RECORD_EVENT + "\ndata: "
               + json.dumps(record, ensure_ascii=False, default=str) + "\n\n")


__all__ = ["TOKEN_ENV", "TOKEN_HEADER", "PRINCIPAL_HEADER", "MEMORY_KEY", "RECORD_EVENT", "ForwardedCaller", "enabled",
           "forwarded_caller", "parse_principal", "make_blueprint"]
