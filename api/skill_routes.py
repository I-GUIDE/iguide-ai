"""HTTP routes for users' skills (plugin-system-plan.md, "Skills"; architecture stage 115).

A Flask blueprint, registered by ``api/server.py`` with one line. It is kept out of that file so
the gateway's extraction (plan, "What moves out of the agent, route by route") can move it whole,
and so two sessions working at once do not edit the same file (plan, "Two tracks at once").

The rules (who sees what, the limits, the checks, where it is stored) live in
``agent_runtime/user_skills.py``. These routes establish the caller and translate. The caller is
established exactly as the examples routes do it, so the same modes identify the same people:
token mode identifies the signed-in user; dev and demo identify nobody, so such a caller sees the
market and is refused anything that needs an owner.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional, Tuple

from flask import Blueprint, Response, jsonify, request

logger = logging.getLogger(__name__)

Caller = Callable[[], Tuple[Any, Optional[Any]]]


def make_blueprint(caller: Caller) -> Blueprint:
    """The skill routes. *caller* returns ``(user, None)`` or ``(None, response)``, as
    ``api.server._examples_caller`` does."""
    from agent_runtime import skill_sources, user_skills

    bp = Blueprint("skills", __name__)

    def error(exc: Exception):
        if isinstance(exc, user_skills.SignInRequired):
            return jsonify({"error": str(exc), "reason": "skills_need_sign_in"}), 403
        if isinstance(exc, user_skills.NotOpen):
            return jsonify({"error": str(exc), "reason": "not_open_to_you"}), 403
        body = {"error": str(exc)}
        if isinstance(exc, user_skills.Invalid) and exc.issues:
            body["issues"] = exc.issues
        return jsonify(body), exc.status

    def guarded(handler):
        def wrapper(*args, **kwargs):
            user, refused = caller()
            if refused:
                return refused
            try:
                return handler(user, *args, **kwargs)
            except user_skills.SkillStoreError as exc:
                return error(exc)
            except skill_sources.SourceError as exc:
                return jsonify({"error": str(exc), "reason": "github"}), exc.status
            except Exception as exc:  # noqa: BLE001
                logger.error("Error on skills: %s", exc, exc_info=True)
                return jsonify({"error": f"Internal server error: {exc}"}), 500
        wrapper.__name__ = handler.__name__
        return wrapper

    def submitted_files():
        """A zip under ``file``, or ``SKILL.md`` text under ``skillMd`` (JSON or form)."""
        upload = request.files.get("file")
        if upload is not None:
            return user_skills.files_from_zip(upload.stream)
        data = request.get_json(silent=True) or {}
        # A subagent definition pasted as its AGENT.md (stage 130).
        agent = (data.get("agentMd") if isinstance(data, dict) else None) or request.form.get("agentMd")
        if agent:
            return user_skills.files_from_agent_md(agent)
        text = data.get("skillMd") if isinstance(data, dict) else None
        text = text or request.form.get("skillMd")
        if not text:
            raise user_skills.Invalid("send a zip of the skill's directory as `file`, or its "
                                      "SKILL.md text as `skillMd`")
        return user_skills.files_from_skill_md(text)

    @bp.route("/agent/skills", methods=["GET", "POST"])
    @guarded
    def skills(user):
        """GET: ``{mine, installed, market, canCreate, canShare, notOpen, asked, limits}``. POST: store a new
        skill (a zip as ``file``, or ``skillMd`` text), installed for its owner; 201 with the skill."""
        if request.method == "GET":
            groups = user_skills.list_for(user)
            from agent_runtime import access, subagents

            return jsonify({**{k: [user_skills.view(r, user) for r in v] for k, v in groups.items()},
                            "canCreate": access.may(user, "create"), "canShare": access.may(user, "share"),
                            # Why not, for someone signed in who may not, and what they asked an admin for
                            # (stage 365).
                            "notOpen": access.refusals(user), "asked": access.asked(getattr(user, "id", None)),
                            "limits": user_skills.limits(),
                            # Whether the Reports queue and the Verify button are this caller's.
                            "canModerate": user_skills.is_moderator(user),
                            # Whether an installed subagent definition is used at all here.
                            "subagentsEnabled": subagents.enabled(),
                            # Unread notices, and for a moderator the reports waiting (stage 291).
                            **user_skills.notices(user)})
        record = user_skills.create(user, submitted_files())
        logger.info("Skill %s created (%s)", record["id"], record.get("name"))
        return jsonify(user_skills.view(record, user, full=True)), 201

    @bp.route("/agent/skills/check", methods=["POST"])
    @guarded
    def check(user):
        """Run the host's checks on a skill without storing it: ``{ok, issues, name, ...}``."""
        result = user_skills.check(submitted_files())
        result.pop("frontmatter", None)
        return jsonify(result)

    def repo_args():
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            data = {}
        return str(data.get("url") or ""), str(data.get("path") or ""), str(data.get("ref") or "")

    @bp.route("/agent/skills/github/preview", methods=["POST"])
    @guarded
    def github_preview(user):
        """POST ``{url, path?, ref?}``: what a fetch would bring, stored nowhere. ``{repo, commit,
        license, skills: [{path, name, description, ok, issues, url}]}``; a directory holding
        several skills lists each."""
        if user is None:
            raise user_skills.SignInRequired("sign in to fetch skills")
        url, path, ref = repo_args()
        return jsonify(skill_sources.preview(skill_sources.parse_repo(url, path=path, ref=ref)))

    @bp.route("/agent/skills/github", methods=["POST"])
    @guarded
    def github_import(user):
        """POST ``{url, path?, ref?}``: fetch one skill and store it, pinned to the commit; 201."""
        url, path, ref = repo_args()
        record = user_skills.create_from_github(user, url, path=path, ref=ref)
        logger.info("Skill %s fetched from %s", record["id"], (record.get("source") or {}).get("url"))
        return jsonify(user_skills.view(record, user, full=True)), 201

    @bp.route("/agent/skills/<skill_id>/github/check", methods=["POST"])
    @guarded
    def github_check(user, skill_id):
        """The owner asks whether the repository has a newer version. Nothing changes."""
        return jsonify(user_skills.github_check(user, skill_id))

    @bp.route("/agent/skills/<skill_id>/github/update", methods=["POST"])
    @guarded
    def github_update(user, skill_id):
        """The owner takes the repository's current version as a new version of the skill."""
        record = user_skills.github_update(user, skill_id)
        return jsonify(user_skills.view(record, user, full=True))

    @bp.route("/agent/skills/<skill_id>", methods=["GET", "PUT", "DELETE"])
    @guarded
    def one(user, skill_id):
        """GET: the skill with its SKILL.md text. PUT: a new version. DELETE: remove it."""
        if request.method == "GET":
            return jsonify(user_skills.view(user_skills.get(user, skill_id), user, full=True))
        if request.method == "PUT":
            record = user_skills.update(user, skill_id, submitted_files())
            return jsonify(user_skills.view(record, user, full=True))
        user_skills.delete(user, skill_id)
        return jsonify({"deleted": skill_id})

    @bp.route("/agent/skills/<skill_id>/files/<path:path>", methods=["GET"])
    @guarded
    def file(user, skill_id, path):
        """One file of a skill the caller can see, as text when it is text."""
        content = user_skills.file_bytes(user, skill_id, path, request.args.get("version"))
        try:
            return Response(content.decode("utf-8"), mimetype="text/plain; charset=utf-8")
        except UnicodeDecodeError:
            return Response(content, mimetype="application/octet-stream")

    @bp.route("/agent/skills/<skill_id>/view", methods=["GET"])
    @guarded
    def view_page(user, skill_id):
        """The page of an installed plugin's view (stage 139), for the frame the map UI shows it
        in. JSON, never served as a document: the page must not have an address of its own on
        this origin, where it would run signed in as the user."""
        return jsonify(user_skills.view_page(user, skill_id))

    @bp.route("/agent/skills/<skill_id>/export", methods=["GET"])
    @guarded
    def export(user, skill_id):
        """The skill as a zip of its directory, in the layout other agents read."""
        name, data = user_skills.export_zip(user, skill_id, request.args.get("version"))
        return Response(data, mimetype="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @bp.route("/agent/skills/<skill_id>/install", methods=["POST", "DELETE"])
    @guarded
    def install(user, skill_id):
        """POST ``{version?}``: install for the caller, pinned to that version (the latest by
        default). DELETE: uninstall."""
        if request.method == "DELETE":
            user_skills.uninstall(user, skill_id)
            return jsonify({"uninstalled": skill_id})
        data = request.get_json(silent=True) or {}
        record = user_skills.install(user, skill_id, (data or {}).get("version"))
        return jsonify(user_skills.view(record, user))

    @bp.route("/agent/skills/<skill_id>/runs-on", methods=["PUT"])
    @guarded
    def runs_on(user, skill_id):
        """PUT ``{where}``: where the caller's own installed tool plugin runs, ``sandbox`` or a
        registered runner such as their JupyterHub server (stage 193.11)."""
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict) or not isinstance(data.get("where"), str):
            return jsonify({"error": "send {\"where\": \"sandbox\"} or another runner's name"}), 400
        record = user_skills.set_runs_on(user, skill_id, data["where"])
        logger.info("Plugin runs on: %s %s", skill_id, data["where"])
        return jsonify(user_skills.view(record, user))

    @bp.route("/agent/skills/<skill_id>/hosts", methods=["PUT"])
    @guarded
    def plugin_hosts(user, skill_id):
        """PUT ``{hosts: [...]}``: the declared hosts the caller allows this installed plugin to
        reach, for this plugin only (stage 193.12). An empty list takes every grant back."""
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict) or not isinstance(data.get("hosts"), list):
            return jsonify({"error": "send {\"hosts\": [\"api.example.org\"]}, or [] to allow none"}), 400
        record = user_skills.set_plugin_hosts(user, skill_id, data["hosts"])
        logger.info("Plugin hosts: %s %d", skill_id, len(data["hosts"]))
        return jsonify(user_skills.view(record, user))

    @bp.route("/agent/skills/<skill_id>/switch", methods=["PUT"])
    @guarded
    def switch(user, skill_id):
        """PUT ``{on: bool}``: switch an installed skill, tool or subagent on or off for the
        caller's own turns, from their next turn, keeping the install (stage 185). 409 when it is
        not installed."""
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict) or not isinstance(data.get("on"), bool):
            return jsonify({"error": "send {\"on\": true} or {\"on\": false}"}), 400
        record = user_skills.set_on(user, skill_id, data["on"])
        logger.info("Skill switch: %s %s", skill_id, "on" if data["on"] else "off")
        return jsonify(user_skills.view(record, user))

    @bp.route("/agent/skills/<skill_id>/share", methods=["POST", "DELETE"])
    @guarded
    def share(user, skill_id):
        """POST: a share link's token (``{rotate: true}`` makes a new one). DELETE: revoke it,
        which removes the skill from everyone it reached."""
        if request.method == "DELETE":
            user_skills.unshare(user, skill_id)
            return jsonify({"shared": False})
        data = request.get_json(silent=True) or {}
        token = user_skills.share(user, skill_id, rotate=bool((data or {}).get("rotate")))
        return jsonify({"shared": True, "shareToken": token})

    @bp.route("/agent/skills/open", methods=["POST"])
    @guarded
    def open_shared(user):
        """POST ``{token}``: add a linked skill to the caller's list, to read and install."""
        data = request.get_json(silent=True) or {}
        record = user_skills.open_shared(user, (data or {}).get("token"))
        return jsonify(user_skills.view(record, user, full=True))

    @bp.route("/agent/skills/<skill_id>/publish", methods=["POST", "DELETE"])
    @guarded
    def publish(user, skill_id):
        """The owner lists the skill in the market (the checks run again) or unlists it."""
        record = user_skills.set_public(user, skill_id, request.method == "POST")
        return jsonify(user_skills.view(record, user))

    @bp.route("/agent/skills/<skill_id>/takedown", methods=["POST", "DELETE"])
    @guarded
    def takedown(user, skill_id):
        """A moderator removes a skill from everyone but its owner, or restores it."""
        record = user_skills.set_taken_down(user, skill_id, request.method == "POST")
        return jsonify({"id": record["id"], "takenDown": bool(record.get("taken_down"))})

    # --- reports, the moderators' queue and the Verified badge (stage 224) ----------------------

    def body():
        data = request.get_json(silent=True) or {}
        return data if isinstance(data, dict) else {}

    @bp.route("/agent/skills/<skill_id>/report", methods=["POST"])
    @guarded
    def report(user, skill_id):
        """POST ``{reason}``: report an item someone else made to the moderators."""
        record = user_skills.report(user, skill_id, str(body().get("reason") or ""))
        return jsonify(user_skills.view(record, user))

    @bp.route("/agent/skills/reports", methods=["GET"])
    @guarded
    def reports(user):
        """For a moderator: ``{items: [{skill, open, reports: [{reason, at}]}]}``; 404 otherwise."""
        return jsonify({"items": user_skills.reports_queue(user)})

    @bp.route("/agent/skills/<skill_id>/reports/resolve", methods=["POST"])
    @guarded
    def resolve_reports(user, skill_id):
        """POST ``{action: dismiss|takedown}``: a moderator closes the item's open reports."""
        return jsonify(user_skills.resolve_reports(user, skill_id, str(body().get("action") or "")))

    @bp.route("/agent/skills/notices/read", methods=["POST"])
    @guarded
    def notices_read(user):
        """POST ``{ids?}``: mark the caller's own notices read, those named or all (stage 291)."""
        user_skills._require_user(user)
        ids = body().get("ids")
        ids = [str(i) for i in ids] if isinstance(ids, list) else None
        return jsonify({"read": user_skills.mark_notices_read(user, ids)})

    @bp.route("/agent/skills/<skill_id>/verify", methods=["POST", "DELETE"])
    @guarded
    def verify(user, skill_id):
        """A moderator verifies a public item at its current version, or removes the badge."""
        record = user_skills.set_verified(user, skill_id, request.method == "POST")
        return jsonify({"id": record["id"], "verified": user_skills.is_verified(record)})

    return bp


__all__ = ["make_blueprint"]
