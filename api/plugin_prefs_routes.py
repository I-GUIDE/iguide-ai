"""HTTP routes for a user's on/off switches on built-in tools (agent_runtime/plugin_prefs.py;
architecture stage 125). A blueprint registered by ``api/server.py`` beside the skills, rules and
compute-environment ones; the caller is established as those routes establish it.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional, Tuple

from flask import Blueprint, jsonify, request

logger = logging.getLogger(__name__)


def make_blueprint(caller: Callable[[], Tuple[Any, Optional[Any]]]) -> Blueprint:
    from agent_runtime import plugin_prefs

    bp = Blueprint("plugin_prefs", __name__)

    def view(user: Any):
        from agent_runtime import identity

        held = plugin_prefs.held(user)
        out = {"disabled": sorted({*plugin_prefs.disabled(user), *held}), "switchable": plugin_prefs.switchable(),
               # Off for the caller whatever they switch, and why (stage 365).
               "held": held,
               "canEdit": bool(getattr(user, "id", None)),
               # The Market built-ins (stage 182): what the caller installed, and what can be.
               "installed": plugin_prefs.installed(user), "installable": plugin_prefs.installable(),
               # What stays on whatever the caller does, and why (stage 185).
               "alwaysOn": plugin_prefs.always_on()}
        if identity.is_stand_in(user):
            # The shared dev profile (stage 126): the Tools tab says so, since everyone holding
            # this deployment's key shares these settings.
            out["standIn"] = str(user.id).split(":", 1)[1]
        return out

    @bp.route("/agent/tool-switches", methods=["GET"])
    def tool_switches():
        """``{disabled, switchable, canEdit}``: the built-ins the caller switched off, and which
        ones can be."""
        user, refused = caller()
        if refused:
            return refused
        return jsonify(view(user))

    @bp.route("/agent/tool-switches/<plugin_id>", methods=["PUT"])
    def tool_switch(plugin_id: str):
        """``{on: bool}``: switch one built-in on or off for the caller's own turns, from their
        next turn. 400 names the plugins that can be switched; 403 for nobody signed in."""
        user, refused = caller()
        if refused:
            return refused
        if not getattr(user, "id", None):
            return jsonify({"error": "sign in to switch tools off for yourself",
                            "reason": "switches_need_sign_in"}), 403
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict) or not isinstance(data.get("on"), bool):
            return jsonify({"error": "send {\"on\": true} or {\"on\": false}"}), 400
        try:
            plugin_prefs.set_on(user, plugin_id, data["on"])
        except plugin_prefs.PrefsError as exc:
            return jsonify({"error": str(exc)}), 400
        logger.info("Tool switch: %s %s", plugin_id, "on" if data["on"] else "off")
        return jsonify(view(user))

    @bp.route("/agent/tool-installs/<plugin_id>", methods=["PUT"])
    def tool_install(plugin_id: str):
        """``{installed: bool}``: install or uninstall one Market built-in (``offer="install"``)
        for the caller's own turns, from their next turn (stage 182). 400 names the built-ins the
        Market offers; 403 for nobody signed in. Answers as ``GET /agent/tool-switches``."""
        user, refused = caller()
        if refused:
            return refused
        if not getattr(user, "id", None):
            return jsonify({"error": "sign in to install tools for yourself",
                            "reason": "installs_need_sign_in"}), 403
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict) or not isinstance(data.get("installed"), bool):
            return jsonify({"error": "send {\"installed\": true} or {\"installed\": false}"}), 400
        try:
            plugin_prefs.set_installed(user, plugin_id, data["installed"])
        except plugin_prefs.PrefsError as exc:
            return jsonify({"error": str(exc)}), 400
        logger.info("Tool install: %s %s", plugin_id, "installed" if data["installed"] else "uninstalled")
        return jsonify(view(user))

    return bp


__all__ = ["make_blueprint"]
