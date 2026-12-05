"""Who the caller is: sign-in and the API-key gate (gateway G3e).

Moved here from ``api/server.py``, unchanged. The gateway's front calls these to sign a caller in
at the edge, and the agent's own routes import them back, so a deployment without the gateway
behaves as it did. There is one copy, so the front and the agent cannot disagree about a caller,
and a refusal is the same bytes whichever of them answers.

On a request the gateway forwarded, ``_require_user`` returns the gateway's principal instead of
verifying a token (``api/internal_routes.forwarded_caller``), and the key gate passes only when the
gateway ran it itself.
"""
from __future__ import annotations

import dataclasses

import logging
import os
from typing import Any, Optional

from flask import jsonify, request

from agent_runtime import deployment_mode, identity
from api import internal_routes as _internal_routes
from gateway.request_contract import _demo_mode

logger = logging.getLogger(__name__)


def _get_agent_chat_api_key() -> str:
    return str(os.getenv("AGENT_CHAT_API_KEY") or "").strip()


def _extract_presented_api_key() -> str:
    header_key = str(request.headers.get("X-API-KEY") or "").strip()
    if header_key:
        return header_key
    auth = str(request.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def _require_agent_chat_api_key(user: Optional[Any] = None) -> None:
    # A verified user IS a credential, and the stronger one: the API key says only "someone who
    # has the key", the JWT says WHO. Requiring both would mean a signed-in visitor is refused
    # for lacking a key that token mode gives them no way to enter — the settings panel is
    # hidden precisely because there is nothing to paste. Observed live: sign in, then
    # "You are not signed in".
    #
    # The key remains the way a caller with no browser gets in (the eval harness, scripts), so
    # the two are ALTERNATIVES, never a pair.
    if user is not None:
        return
    # Gateway G3a: a turn forwarded by the gateway was gated there (api/internal_routes.py). On a
    # route it only forwards (G3d) it did not run this gate, so it runs here as before.
    _forwarded = _internal_routes.forwarded_caller()
    if _forwarded is not None and _forwarded.key_checked:
        return
    # Checked BEFORE the key is read, so a deployment can keep AGENT_CHAT_API_KEY configured and
    # simply stop enforcing it for the duration of a demo — rather than having to unset the
    # secret and remember to put it back.
    if _demo_mode():
        return
    expected = _get_agent_chat_api_key()
    if not expected:
        return  # auth disabled when key is not configured
    presented = _extract_presented_api_key()
    if not presented or presented != expected:
        raise PermissionError("Forbidden: invalid API key.")


def _service_key_presented() -> bool:
    """True when this request carried the VALID service key (not merely some key)."""
    expected = _get_agent_chat_api_key()
    return bool(expected) and _extract_presented_api_key() == expected


def _token_strict() -> bool:
    """See ``identity.token_strict`` — the memory store needs the same answer."""
    return identity.token_strict()


def _extract_user_token() -> str:
    """The platform access token for this request.

    The cookie is the real path: it is httpOnly, scoped to `.i-guide.io`, and arrives here on
    its own because the UI is served from this same origin. A Bearer value is accepted too, but
    ONLY when it is structurally a JWT — `Authorization: Bearer` is also how a service caller
    presents the API key, and treating that key as a token would turn a valid service request
    into a confusing 403 about signatures.
    """
    cookie = str(request.cookies.get(identity.cookie_name()) or "").strip()
    if cookie:
        return cookie
    auth = str(request.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        value = auth[7:].strip()
        if value.count(".") == 2:
            return value
    return ""


def _require_user():
    """Identify the caller. Returns a ``User``, or None when this deployment has no identity.

    Only token mode identifies anyone. In dev and demo the answer is None and the file store
    keeps scoping by conversation — which is the important part: "no identity" must resolve to
    SESSION scoping, never to one shared owner that every anonymous caller lands in and can
    read each other's files through.
    """
    # Gateway G3a: on a turn the gateway forwarded, the caller is the one it decided.
    forwarded = _internal_routes.forwarded_caller()
    if forwarded is not None:
        return forwarded.user
    if not deployment_mode.is_token():
        return None
    token = _extract_user_token()
    # A service caller — the eval harness, a script, anything without a browser — has no JWT and
    # presents the service key instead. `_require_agent_chat_api_key` already validated it; such
    # a request simply gets no user, and falls back to session scoping like dev mode.
    if not token and _service_key_presented():
        return None
    try:
        # `identify`, not `decode_token`: against production this deployment verifies by ASKING
        # the platform rather than by holding its signing secret. See identity.verify_mode.
        user = identity.identify(token)
        identity.authorize(user)
        # Kept on the caller for the platform's JupyterHub, which signs in with the same token
        # (stage 193.7). The User's repr, equality and to_dict leave it out.
        user = dataclasses.replace(user, credential=token)
    except identity.IdentityError:
        # Non-strict relaxes OWNERSHIP of records written before ownership existed. It does not
        # relax "who are you", and it never did anyone a favour by trying: a signed-out visitor
        # whose identity error was swallowed here fell through to the API-key gate and was told
        # "Forbidden: invalid API key" — a message about a credential token mode gives them no
        # way to enter, for a problem that is actually "please sign in". Observed live.
        #
        # A caller holding the service key is the one exception, because it is a real credential
        # and belongs to something without a browser.
        if not _token_strict() and _service_key_presented():
            return None
        raise
    return user


def _identity_reason(exc: Exception) -> str:
    """One vocabulary for "why not", shared by the refusals and by /agent/whoami.

    /agent/whoami answers 200 by design — it exists to EXPLAIN a refusal, so it cannot make
    one — which means a client reading it has no status code to act on. Without this it would
    have to match on the prose in `reason`, and the whole point of labelling refusals was that
    nobody should ever do that. Derived from the same exception here so the two cannot drift:
    a 401 on /agent/chat and a `token_expired` from whoami are the same fact.
    """
    if isinstance(exc, identity.TokenExpired):
        return "token_expired"
    if isinstance(exc, identity.InsufficientRole):
        return "insufficient_role"
    if isinstance(exc, identity.TokenMissing):
        return "not_signed_in"
    if isinstance(exc, identity.IdentityNotConfigured):
        return "identity_not_configured"
    return "token_invalid"


def _identity_error_response(exc: Exception):
    """Map an identity failure to a status a client can ACT on without reading prose.

    401 and 403 mean different things here and the split is the whole contract: 401 says the
    token was fine and has simply aged out, so refresh once and retry; 403 says stop. Collapsing
    them leaves the UI unable to tell those apart, so it either never refreshes or refreshes
    forever against a token that will never validate. `reason` carries the same distinction in
    machine-readable form, because a client should never have to match on an error string.
    """
    if isinstance(exc, identity.TokenExpired):
        return jsonify({"error": "Your session has expired.",
                        "reason": "token_expired"}), 401
    if isinstance(exc, identity.InsufficientRole):
        # The NAMES travel with the numbers. The threshold is the platform's scale, which the
        # client has no way to learn; without these it can only say "role 8 needs 4 or lower",
        # or hardcode a copy of the scale that stops matching the day a tier is added.
        return jsonify({"error": "This account is not permitted to use the agent.",
                        "reason": "insufficient_role",
                        "role": exc.role, "requiredRole": exc.required,
                        "roleName": identity.role_name(exc.role),
                        "requiredRoleName": identity.role_name(exc.required)}), 403
    if isinstance(exc, identity.TokenMissing):
        return jsonify({"error": "Please sign in to use the agent.",
                        "reason": "not_signed_in"}), 403
    if isinstance(exc, identity.IdentityNotConfigured):
        # Fails CLOSED: a deployment that cannot verify identity must not serve as if it had.
        logger.error("Identity misconfigured: %s", exc)
        return jsonify({"error": "Server misconfiguration: identity is not configured.",
                        "reason": "identity_not_configured"}), 500
    return jsonify({"error": "Please sign in to use the agent.",
                    "reason": "token_invalid"}), 403


def _request_chat_only(data: dict) -> bool:
    """Whether this chat request runs chat-only (agent_runtime/client_profile.py): the body's
    ``chatOnly``, a key in ``AGENT_CHAT_ONLY_KEYS``, or a source in ``AGENT_CHAT_ONLY_SOURCES``.
    The source is nginx's ``X-Real-IP`` (the API listens on loopback only), with the socket
    address as a fallback for a caller that reaches the app directly."""
    from agent_runtime.client_profile import wants_chat_only

    return wants_chat_only(
        data, presented_key=_extract_presented_api_key(),
        source_addresses=[request.headers.get("X-Real-IP") or "", request.remote_addr or ""])


__all__ = ["_request_chat_only", "_get_agent_chat_api_key", "_extract_presented_api_key", "_require_agent_chat_api_key",
           "_service_key_presented", "_token_strict", "_extract_user_token", "_require_user",
           "_identity_reason", "_identity_error_response"]
