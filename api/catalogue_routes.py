"""HTTP routes of the shared catalogue (architecture stage 367), the same for every kind of item.

The rule is in ``agent_runtime/catalogue.py``. An item's id says which store has it: ``sk_…`` for skills,
tools and subagents, and ``ex_…`` for workflows.
"""
from __future__ import annotations

import functools
import logging
from typing import Any, Callable, Dict, Optional, Tuple

from flask import Blueprint, jsonify, request

from agent_runtime import catalogue

logger = logging.getLogger(__name__)

Caller = Callable[[], Tuple[Any, Optional[Any]]]


def refusal(exc: catalogue.StoreError):
    """What either store refused, as a response, with the reason a page can act on and the checks that failed."""
    body: Dict[str, Any] = {"error": str(exc)}
    if isinstance(exc, catalogue.SignInRequired):
        body["reason"] = "skills_need_sign_in"
    elif isinstance(exc, catalogue.NotOpen):
        body["reason"] = "not_open_to_you"
    if getattr(exc, "issues", None):
        body["issues"] = exc.issues
    return jsonify(body), exc.status


def make_blueprint(caller: Caller) -> Blueprint:
    """The catalogue's routes. *caller* returns ``(user, None)`` or ``(None, response)``."""
    bp = Blueprint("catalogue", __name__)

    def guarded(handler):
        @functools.wraps(handler)
        def wrapper(*args, **kwargs):
            user, refused = caller()
            if refused:
                return refused
            try:
                return jsonify(handler(user, *args, **kwargs))
            except catalogue.StoreError as exc:
                return refusal(exc)
            except Exception as exc:  # noqa: BLE001
                logger.error("Error on the catalogue: %s", exc, exc_info=True)
                return jsonify({"error": f"Internal server error: {exc}"}), 500
        return wrapper

    def body() -> Dict[str, Any]:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    @bp.route("/agent/catalogue/<item_id>/listing", methods=["POST", "DELETE"])
    @guarded
    def listing(user, item_id):
        """POST: its owner asks to have the item listed, as it is now. DELETE: they take that back, or take
        the item off the list. Answers with the item."""
        change = catalogue.ask if request.method == "POST" else catalogue.withdraw
        return catalogue.view(change(user, item_id), user)

    @bp.route("/agent/catalogue/<item_id>/report", methods=["POST"])
    @guarded
    def report(user, item_id):
        """POST ``{reason}``: report an item someone else made to the moderators."""
        return catalogue.view(catalogue.report(user, item_id, body().get("reason")), user)

    @bp.route("/agent/catalogue/review", methods=["GET"])
    @guarded
    def queue(user):
        """For a moderator: ``{items, takenDown}``, what waits for them and what one took down. 404 otherwise."""
        return catalogue.queue(user)

    @bp.route("/agent/catalogue/<item_id>/review", methods=["GET", "POST"])
    @guarded
    def review(user, item_id):
        """GET: one item of the queue in full, with what changed since the version that is listed. POST
        ``{action, version?, reason?}``: a moderator's answer; answers with the queue."""
        if request.method == "GET":
            return catalogue.review(user, item_id)
        sent = body()
        catalogue.decide(user, item_id, str(sent.get("action") or ""), version=sent.get("version"),
                         reason=sent.get("reason"))
        return catalogue.queue(user)

    return bp


__all__ = ["make_blueprint", "refusal"]
