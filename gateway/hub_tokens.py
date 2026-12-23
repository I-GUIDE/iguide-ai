"""A user's JupyterHub token, made by the gateway (stage 362).

The platform's hub is reached as each user (``platform_jupyter/hub_auth.py``): their platform token signs in
there, and a hub token is made for their own server, for an hour. The platform token itself can act as its
user anywhere on the platform, so behind the gateway the agent does not get it. The front signs in at the
hub, and the agent asks the front for the hub token when a hub tool needs one.

What it asks with is a **ticket**: the caller's id and platform token, sealed with a key that only this process
has. The front sends one along with each request of a signed-in caller (``along``), so an agent can ask only
for the users whose requests it was given, and cannot read what it holds.

``POST /internal/hub-token``, with the gateway's token and a ticket as the body, answers ``{user, token}``, or
``{error}`` in the hub's words: 403 when the hub does not let this user in, and their requests of the next ten
minutes then bring no ticket. nginx passes on ``/agent/`` only, so nobody outside can ask.

It is on when the front has the hub's address and ``AGENT_PLATFORM_JUPYTER_AUTH=jwt``. The agent needs the same
two, and ``AGENT_GATEWAY_URL``, where it reaches the front.
"""
from __future__ import annotations

import json
from typing import Any, Dict

from cryptography.fernet import Fernet, InvalidToken
from flask import Blueprint, abort, jsonify, request

from agent_runtime.plugins.packages import platform_jupyter
from agent_runtime.plugins.packages.platform_jupyter import hub_auth
from agent_runtime.plugins.packages.platform_jupyter.hub import HubError
from api import internal_routes

TICKET_SECONDS = 2 * 3600       # longer than a turn may take
_SEAL = Fernet(Fernet.generate_key())


def enabled() -> bool:
    return platform_jupyter.jwt_mode() and platform_jupyter.configured()


def along(user: Any) -> Dict[str, str]:
    """The header with this caller's ticket, or nothing: no caller, no platform token, no hub, or one that has
    just turned them away."""
    credential = getattr(user, "credential", "")
    if not (credential and enabled()) or hub_auth.refused(platform_jupyter.hub_url(), credential):
        return {}
    ticket = _SEAL.encrypt(json.dumps([str(user.id), credential]).encode())
    return {internal_routes.HUB_HEADER: ticket.decode()}


def make_blueprint() -> Blueprint:
    bp = Blueprint("hub_tokens", __name__)

    @bp.route(hub_auth.FRONT_PATH, methods=["POST"])
    def hub_token():
        if not (internal_routes.token_ok() and enabled()):
            abort(404)
        try:
            user_id, credential = json.loads(_SEAL.decrypt(request.get_data(), ttl=TICKET_SECONDS))
        except InvalidToken:
            return jsonify({"error": "the gateway no longer has the sign-in that this request came with, because it "
                                     "restarted or the request is hours old; ask again in a new message"}), 410
        try:
            name, token = hub_auth.held(platform_jupyter.hub_url(), user_id, credential)
        except HubError as exc:
            return jsonify({"error": str(exc)}), 403 if isinstance(exc, hub_auth.Refused) else 502
        return jsonify({"user": name, "token": token})

    return bp


__all__ = ["along", "enabled", "make_blueprint"]
