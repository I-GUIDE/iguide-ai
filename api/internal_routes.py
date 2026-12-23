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

**G3d, every forwarded route.** With the token, the gateway's principal is believed on any other
route too (a ``before_app_request`` hook), so the agent verifies no token and holds no signing
secret. A sign-in the gateway refused travels as ``{"refused": {...}}`` and is raised again where
the route asks who its caller is, so the answer is the agent's own. The API-key gate still runs
in the agent on these routes, on the forwarded key. ``AGENT_GATEWAY_NO_SECRETS=1`` makes the agent
refuse to start while it still holds one of the secrets the gateway holds for it
(``held_secrets``).

**Stage 359, an admin's GitHub account.** The gateway keeps the accounts (``agent_runtime/github_link.py``).
``X-Iguide-Github`` on an admin's own request brings theirs: ``{"owner": ..., "account": {...}}``, with
``null`` for an account when they have connected none. It is believed on the same terms as the principal.

**Stage 362, a user's JupyterHub.** The agent has no platform sign-in of a caller's to present to the
hub. ``X-Iguide-Hub`` brings a ticket with which it can ask the front for their hub token
(``gateway/hub_tokens.py``). It stays on the caller (``identity.User.ticket``), read on the same terms.

**G3b, history pushed in.** When the gateway answers storage, the body also carries
``gatewayMemory``: ``{memoryId, history, loadError}``, the conversation the gateway loaded after its
own ownership check. The service reads the history from there instead of the store
(``agent_runtime/pushed_memory.py``), and leaves the two writes it would have made. They come back to
the gateway as the stream's last event, ``gateway_turn_record``, which the gateway writes and never
relays. Without ``gatewayMemory`` the agent reads and writes the store itself, as before. Only this
route reads the key; the public route ignores it, and the gateway strips a client's own copy.

**Stage 340, a rewind.** ``gatewayMemory.rewindTo`` on a turn that edits an earlier message: the
gateway will cut its store to that many turns once the agent has rewound. The agent says so with
``gateway_turn_rewound``, the stream's first event, because the record at the end never comes when
the client goes away. A refused edit sends no such event, and nothing is cut.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
from contextvars import ContextVar
from typing import Any, Callable, Iterable, Iterator, Optional

from flask import Blueprint, Response, abort, make_response, request

from agent_runtime import pushed_memory

logger = logging.getLogger(__name__)

TOKEN_ENV = "AGENT_GATEWAY_TOKEN"
TOKEN_HEADER = "X-Iguide-Gateway-Token"
PRINCIPAL_HEADER = "X-Iguide-Principal"
ACCOUNT_HEADER = "X-Iguide-Github"
HUB_HEADER = "X-Iguide-Hub"
# G3b: the history the gateway loaded, in the turn's body, and the record it takes back.
MEMORY_KEY = "gatewayMemory"
RECORD_EVENT = "gateway_turn_record"
REWOUND_EVENT = "gateway_turn_rewound"
_ENV_TOKEN = "iguide.gateway.forwarded_token"


class ForwardedCaller:
    """The caller as the gateway decided it.

    ``user`` is None for a service-key or anonymous caller, which is what ``_require_user`` returns
    for those today. When the gateway's sign-in REFUSED the caller (G3d: an expired token, a role
    that is not permitted), reading ``user`` raises that same ``IdentityError``, so the agent's
    route answers the refusal exactly as when it verified the token itself.

    ``key_checked``: the gateway already ran the API-key gate for this request (the chat stream).
    False on a route the gateway only forwards, where the agent runs its own gate on the forwarded
    key as before."""

    def __init__(self, user: Any = None, *, error: Optional[Exception] = None,
                 key_checked: bool = True) -> None:
        self._user = user
        self._error = error
        self.key_checked = key_checked

    @property
    def user(self) -> Any:
        if self._error is not None:
            raise self._error
        return self._user


_FORWARDED: ContextVar[Optional[ForwardedCaller]] = ContextVar("gateway_forwarded_caller",
                                                               default=None)


def enabled() -> bool:
    return bool((os.getenv(TOKEN_ENV) or "").strip())


NO_SECRETS_ENV = "AGENT_GATEWAY_NO_SECRETS"
# What the gateway holds so the agent need not (G3d): the platform's signing secret (the front
# signs callers in), the search cluster's and the conversation store's credentials (the search
# proxy and the front), the model keys (the model proxy, G1), and the half that opens users' keys
# (the egress proxy, stage 294).
SECRET_NAMES = (
    "JWT_ACCESS_TOKEN_SECRET",
    "OPENSEARCH_PASSWORD", "OPENSEARCH_PASSWORD_DEV", "OPENSEARCH_PASSWORD_PROD",
    "OPENAI_KEY", "OPENAI_API_KEY", "LUMEN_API_KEY", "ANVILGPT_KEY", "VLLM_API_KEY",
    "AGENT_PLATFORM_JUPYTER_TOKEN",
    # Admins' own GitHub accounts (stage 207): the App's secret and the key their tokens are sealed with.
    "AGENT_GITHUB_APP_CLIENT_SECRET", "AGENT_GITHUB_LINK_KEY",
    "AGENT_CODE_EXEC_EGRESS_KEYS_PRIVATE",
)


def held_secrets() -> list:
    """The names in ``SECRET_NAMES`` this process holds a real value for. The model proxy's
    placeholder key is not one."""
    from agent_runtime import model_proxy

    return [name for name in SECRET_NAMES
            if (os.getenv(name) or "").strip() not in ("", model_proxy.PLACEHOLDER_KEY)]


def assert_no_secrets() -> None:
    """With ``AGENT_GATEWAY_NO_SECRETS=1``, refuse to start while a secret is still here. A
    deployment that says the agent holds none should not run one that quietly does."""
    if (os.getenv(NO_SECRETS_ENV) or "").strip().lower() not in {"1", "true", "yes", "on"}:
        return
    held = held_secrets()
    if held:
        raise RuntimeError(
            f"{NO_SECRETS_ENV}=1 but this process still holds: {', '.join(held)}. Remove them "
            "from the agent's environment (the gateway holds them), or unset the flag.")
    if not enabled():
        raise RuntimeError(f"{NO_SECRETS_ENV}=1 needs {TOKEN_ENV}: without the gateway's sign-in "
                           "this agent could identify nobody.")


def forwarded_caller() -> Optional[ForwardedCaller]:
    """The gateway's principal while an internal route establishes its caller, else None."""
    return _FORWARDED.get()


def token_ok() -> bool:
    """Whether this request carries the token that the gateway and its agents share."""
    want = (os.getenv(TOKEN_ENV) or "").strip()
    got = (request.headers.get(TOKEN_HEADER) or "").strip()
    return bool(want) and hmac.compare_digest(want.encode(), got.encode())


_REFUSALS = ("TokenMissing", "TokenExpired", "TokenInvalid", "InsufficientRole",
             "IdentityNotConfigured")


def refusal_header(exc: Exception) -> str:
    """The gateway's sign-in refusal, for ``X-Iguide-Principal`` (G3d)."""
    out = {"type": type(exc).__name__, "message": str(exc)}
    if hasattr(exc, "role") and hasattr(exc, "required"):
        out.update(role=exc.role, required=exc.required)
    return json.dumps({"refused": out})


def parse_refusal(data: Any) -> Optional[Exception]:
    """The ``IdentityError`` a ``{"refused": ...}`` principal stands for, or None when the
    principal is not a refusal. An unknown kind is refused as invalid, never let through."""
    from agent_runtime import identity

    if not (isinstance(data, dict) and "refused" in data):
        return None
    info = data.get("refused")
    kind = info.get("type") if isinstance(info, dict) else None
    if kind == "InsufficientRole":
        return identity.InsufficientRole(int(info.get("role")), int(info.get("required")))
    if kind in _REFUSALS:
        return getattr(identity, kind)(str(info.get("message") or ""))
    return identity.TokenInvalid("the gateway refused this caller")


def parse_principal(raw: Optional[str], ticket: Optional[str] = None) -> Any:
    """A ``User`` from the header, with the ``ticket`` that came beside it, or None. A malformed header
    is refused, never read as anonymous: an unparseable principal is a gateway bug, not a caller with no
    identity."""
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
    return identity.User(id=str(data["id"]), role=role, ticket=ticket or "")


def make_blueprint(stream_view: Callable[[], Response]) -> Blueprint:
    """``stream_view`` is ``api.server.agent_chat_stream``, passed in to avoid a circular import."""
    bp = Blueprint("gateway_internal", __name__)
    assert_no_secrets()
    if not enabled():
        return bp

    @bp.route("/internal/agent/chat/stream", methods=["POST"])
    def internal_chat_stream():
        if not token_ok():
            abort(404)
        try:
            user = parse_principal(request.headers.get(PRINCIPAL_HEADER), request.headers.get(HUB_HEADER))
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
            response = make_response(stream_view())     # a refusal is a tuple, not a response
        finally:
            _FORWARDED.reset(token)
        if pushed is not None:
            response.response = _with_turn_record(response.response, pushed)
        return response

    @bp.before_app_request
    def _forwarded_route():
        """G3d: any other route the gateway forwards carries its sign-in too, so the agent
        verifies no token and needs no signing secret. The principal is believed only with the
        gateway's token; with a wrong or missing one the request is a 404, whatever the route."""
        if request.path.startswith("/internal/") or PRINCIPAL_HEADER not in request.headers:
            return None
        if not token_ok():
            abort(404)
        try:
            data = json.loads((request.headers.get(PRINCIPAL_HEADER) or "null").strip() or "null")
            error = parse_refusal(data)
            user = None if error is not None else parse_principal(
                request.headers.get(PRINCIPAL_HEADER), request.headers.get(HUB_HEADER))
            if ACCOUNT_HEADER in request.headers:
                from agent_runtime import github_link

                sent = json.loads(request.headers[ACCOUNT_HEADER])
                github_link.take(sent["owner"], sent["account"])
        except (KeyError, ValueError, TypeError) as exc:
            logger.error("gateway sent an unreadable principal or account: %s", exc)
            abort(400)
        # The route runs its own API-key gate on the forwarded key: the gateway did not run it.
        request.environ[_ENV_TOKEN] = _FORWARDED.set(
            ForwardedCaller(user, error=error, key_checked=False))
        return None

    @bp.teardown_app_request
    def _forwarded_route_done(_exc):
        token = request.environ.pop(_ENV_TOKEN, None)
        if token is not None:
            try:
                _FORWARDED.reset(token)
            except ValueError:
                _FORWARDED.set(None)

    return bp


def _with_turn_record(inner: Iterable[Any], pushed: "pushed_memory.PushedTurn") -> Iterator[Any]:
    """The view's stream with the gateway's history in reach of the service, and the turn's record
    appended as the last event (``gateway_turn_record``) for the gateway to write and drop.

    The history must be set while the stream RUNS, not while the view returns: the service reads
    it from inside the generator, which the server iterates after this route has returned."""
    token = pushed_memory.push(pushed)
    told = False
    try:
        for chunk in inner:
            if pushed.rewound and not told:
                told = True
                yield f"event: {REWOUND_EVENT}\ndata: {{}}\n\n"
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


__all__ = ["TOKEN_ENV", "TOKEN_HEADER", "PRINCIPAL_HEADER", "MEMORY_KEY", "RECORD_EVENT",
           "REWOUND_EVENT", "NO_SECRETS_ENV", "SECRET_NAMES", "held_secrets", "assert_no_secrets", "ForwardedCaller", "enabled",
           "forwarded_caller", "parse_principal", "parse_refusal", "refusal_header", "make_blueprint", "token_ok",
           "HUB_HEADER"]
