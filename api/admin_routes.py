"""Admin mode's entry point (architecture stage 168; docs/plugin-system-plan.md, Phase 3).

``POST /agent/admin/changes`` ``{task, base?, dryRun?}`` starts a run that ends in a draft pull request
when the host's gate passes (a dry run ends graded, with the pull request it would open, stage 173) (``agent_runtime/admin_run.py``), and answers 202 with the job. ``GET
/agent/admin/changes`` lists the caller's jobs and ``GET /agent/admin/changes/<id>`` reads one.

Who may: a signed-in admin (role 2 or lower) in token mode; in dev mode an I-GUIDE account with the
admin role, or the configured API key (stage 172); the developer in local mode. Never demo mode. The caller is decided in
``api/server.py`` (``_admin_mode_caller``), which this blueprint is handed, as the other blueprints
are handed theirs.
"""
from __future__ import annotations

from typing import Any, Callable, Optional, Tuple

from flask import Blueprint, jsonify, request

Caller = Callable[[], Tuple[Optional[str], Any]]


def make_blueprint(caller: Caller) -> Blueprint:
    from agent_runtime import admin_run

    bp = Blueprint("admin_changes", __name__)

    @bp.route("/agent/admin/changes", methods=["GET", "POST"])
    def changes():
        owner, refused = caller()
        if refused is not None:
            return refused
        if request.method == "GET":
            return jsonify({"jobs": admin_run.list_jobs(owner)})
        data = request.get_json(silent=True) or {}
        try:
            job = admin_run.start(str(data.get("task") or ""), owner, base=str(data.get("base") or ""),
                                  dry_run=data.get("dryRun") is True)
        except admin_run.AdminRunError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(job), 202

    @bp.route("/agent/admin/changes/<job_id>", methods=["GET"])
    def change(job_id):
        owner, refused = caller()
        if refused is not None:
            return refused
        record = admin_run.get(job_id, owner)
        if record is None:
            return jsonify({"error": "no such job"}), 404
        return jsonify(record)

    return bp
