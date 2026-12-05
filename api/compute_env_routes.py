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
        proxy applies them. PUT ``{level?, hosts?, getOnly?, packages?, setup?}``: change them (new
        packages or a new script start the user's cache building, stage 295); 400 names the problem. A level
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
            compute_env.save(user, level=data.get("level", "keep"), hosts=data.get("hosts"),
                             get_only=data.get("getOnly"), packages=data.get("packages"),
                             setup=data.get("setup"))
            logger.info("Compute environment saved")
            if "packages" in data or "setup" in data:
                _start_build(user)
            return jsonify(compute_env.view(user))
        except compute_env.EnvError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:  # noqa: BLE001
            logger.error("Error on compute environment: %s", exc, exc_info=True)
            return jsonify({"error": f"Internal server error: {exc}"}), 500

    def _start_build(user: Any) -> None:
        from agent_runtime import user_packages

        try:
            user_packages.build_in_background(user_packages.executor(), user)
        except Exception:  # noqa: BLE001 - the record is saved; the next run starts the build
            logger.warning("Could not start the package build", exc_info=True)

    @bp.route("/agent/compute-env/build", methods=["POST"])
    def agent_compute_env_build():
        """POST: build the caller's package cache again (after a failure, or to retry). The
        response is the panel's view; the build runs in the background."""
        user, refused = caller()
        if refused:
            return refused
        if not getattr(user, "id", None):
            return jsonify({"error": "sign in to keep a compute environment",
                            "reason": "compute_env_needs_sign_in"}), 403
        from agent_runtime import user_packages

        user_packages.forget_failure(user)
        _start_build(user)
        return jsonify(compute_env.view(user))

    @bp.route("/agent/compute-env/keys", methods=["POST"])
    def agent_compute_env_add_key():
        """POST ``{host, value, header?, prefix?, param?}``: save a key for one host (step 4,
        stage 294). The value is sealed to the egress proxy before anything is stored, and no
        response or log line carries it; the response is the panel's view, which lists where each
        key goes and never the key."""
        user, refused = caller()
        if refused:
            return refused
        if not getattr(user, "id", None):
            return jsonify({"error": "sign in to keep a compute environment",
                            "reason": "compute_env_needs_sign_in"}), 403
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return jsonify({"error": "send an object: {host, value, header?, prefix?, param?}"}), 400
        try:
            compute_env.add_key(user, data.get("host"), data.get("value"), header=data.get("header"),
                                prefix=data.get("prefix"), param=data.get("param"))
            logger.info("Compute environment: key saved")
            return jsonify(compute_env.view(user))
        except compute_env.EnvError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:  # noqa: BLE001 - the message names the type only: never the key
            logger.error("Error saving a key: %s", type(exc).__name__)
            return jsonify({"error": "Internal server error while saving the key"}), 500

    @bp.route("/agent/compute-env/keys/<host>", methods=["DELETE"])
    def agent_compute_env_remove_key(host: str):
        user, refused = caller()
        if refused:
            return refused
        if not getattr(user, "id", None):
            return jsonify({"error": "sign in to keep a compute environment",
                            "reason": "compute_env_needs_sign_in"}), 403
        try:
            compute_env.remove_key(user, host)
            return jsonify(compute_env.view(user))
        except compute_env.EnvError as exc:
            return jsonify({"error": str(exc)}), 400

    return bp


__all__ = ["make_blueprint"]
