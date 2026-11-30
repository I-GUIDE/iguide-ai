"""HTTP routes for a user's own rules (agent_runtime/rules.py; architecture stage 119).

A blueprint, registered by ``api/server.py`` beside the skills one, so the gateway can move it
whole. The caller is established as the examples and skills routes establish it.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional, Tuple

from flask import Blueprint, jsonify, request

logger = logging.getLogger(__name__)


def make_blueprint(caller: Callable[[], Tuple[Any, Optional[Any]]]) -> Blueprint:
    from agent_runtime import rules

    bp = Blueprint("rules", __name__)

    @bp.route("/agent/rules", methods=["GET", "PUT"])
    def agent_rules():
        """GET: ``{deployment, mine, canEdit}``. PUT ``{rules: [...]}``: replace the caller's own
        rules, validated; 400 names the first problem. A rule only restricts: it asks before or
        refuses a tool call, or checks the answer."""
        user, refused = caller()
        if refused:
            return refused
        uid = getattr(user, "id", None)
        try:
            if request.method == "GET":
                return jsonify({"deployment": rules.deployment_rules(), "mine": rules.user_rules(uid),
                                "canEdit": bool(uid), "limit": rules.MAX_RULES})
            if not uid:
                return jsonify({"error": "sign in to keep your own rules",
                                "reason": "rules_need_sign_in"}), 403
            data = request.get_json(silent=True) or {}
            saved = rules.save_user_rules(uid, data.get("rules") if isinstance(data, dict) else data)
            logger.info("Rules saved: %d", len(saved))
            return jsonify({"mine": saved})
        except rules.RuleError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:  # noqa: BLE001
            logger.error("Error on rules: %s", exc, exc_info=True)
            return jsonify({"error": f"Internal server error: {exc}"}), 500

    return bp


__all__ = ["make_blueprint"]
