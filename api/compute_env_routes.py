"""HTTP routes for a user's compute environment (agent_runtime/compute_env.py; architecture
stage 124). A blueprint registered by ``api/server.py`` beside the skills and rules ones, so the
gateway can move it whole. The caller is established as those routes establish it.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional, Tuple

from flask import Blueprint, jsonify, request

logger = logging.getLogger(__name__)


def make_blueprint(caller: Callable[[], Tuple[Any, Optional[Any]]]) -> Blueprint:
    from agent_runtime import compute_env

    bp = Blueprint("compute_env", __name__)

    @bp.route("/agent/compute-env", methods=["GET", "PUT"])
    def agent_compute_env():
        """GET: the caller's level and hosts, the deployment's ceiling, and whether the egress
        proxy applies them. PUT ``{level?, hosts?}``: change them; 400 names the problem. A level
        above the deployment's is refused, as is a blocked, local or address-only host."""
        user, refused = caller()
        if refused:
            return refused
        try:
            if request.method == "GET":
                return jsonify(compute_env.view(user))
            if not getattr(user, "id", None):
                return jsonify({"error": "sign in to keep a compute environment",
                                "reason": "compute_env_needs_sign_in"}), 403
            data = request.get_json(silent=True) or {}
            if not isinstance(data, dict):
                return jsonify({"error": "send an object: {level, hosts}"}), 400
            compute_env.save(user, level=data.get("level", "keep"), hosts=data.get("hosts"))
            logger.info("Compute environment saved")
            return jsonify(compute_env.view(user))
        except compute_env.EnvError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:  # noqa: BLE001
            logger.error("Error on compute environment: %s", exc, exc_info=True)
            return jsonify({"error": f"Internal server error: {exc}"}), 500

    return bp


__all__ = ["make_blueprint"]
