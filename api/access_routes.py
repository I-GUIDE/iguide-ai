"""HTTP routes for who may do what (``agent_runtime/access.py``; architecture stage 365).

A blueprint, registered by ``api/server.py``. Behind the gateway the front answers both itself, as it
answers ``/agent/whoami``: the person who asks for access is one that every other route refuses.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional, Tuple

from flask import Blueprint, jsonify, request

logger = logging.getLogger(__name__)

Caller = Callable[[], Tuple[Any, Optional[Any]]]


def make_blueprint(signed_in: Caller, admin: Caller) -> Blueprint:
    """*signed_in* returns whoever the platform says is calling, whether or not they may use the agent;
    *admin* only an admin. Both return ``(user, None)`` or ``(None, response)``."""
    from agent_runtime import access, identity
    from agent_runtime.plugins.profile import RIGHTS

    bp = Blueprint("access", __name__)

    def body() -> dict:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    @bp.route("/agent/access/requests", methods=["POST"])
    def ask_for_access():
        """POST ``{right?, note?}``: someone signed in asks for a right they do not have, to ``use`` the
        agent if they name none. The admins see the request, with the note, until one of them answers it."""
        user, refused = signed_in()
        if refused:
            return refused
        right = str(body().get("right") or "use")
        if right in RIGHTS and access.may(user, right):
            return jsonify({"permitted": True, "asked": False})
        try:
            access.ask(user, right, body().get("note"))
        except access.AccessError as exc:
            return jsonify({"error": str(exc)}), 409
        logger.info("An account of role %s asks for: %s", user.role, right)
        return jsonify({"permitted": False, "asked": True}), 201

    @bp.route("/agent/admin/people", methods=["GET", "PUT"])
    def people():
        """GET: ``{roles, people}``: which role has each right by itself, and the people an admin named or
        who asked. PUT ``{id, rights, note?}``: name a person for ``rights`` (use, create, share, moderate),
        or, with none, take them off the list. Answers as GET."""
        user, refused = admin()
        if refused:
            return refused
        try:
            if request.method == "PUT":
                data = body()
                if not isinstance(data.get("rights"), list):
                    return jsonify({"error": "send {\"id\": …, \"rights\": [\"use\"]}, or [] for none"}), 400
                access.name(data.get("id"), data["rights"], data.get("note"), by=str(user.id))
                logger.info("An admin named a person for: %s", ", ".join(map(str, data["rights"])) or "nothing")
            rows = access.people()
        except access.AccessError as exc:
            return jsonify({"error": str(exc)}), 400
        for row in rows:
            if row["asked"]:
                row["asked"] = {**row["asked"], "roleName": identity.role_name(row["asked"].get("role"))}
        return jsonify({"roles": access.roles(), "people": rows})

    return bp


__all__ = ["make_blueprint"]
