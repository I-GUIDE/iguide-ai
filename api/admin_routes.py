"""Admin mode's entry point (architecture stage 168; docs/plugin-system-plan.md, Phase 3).

``POST /agent/admin/changes`` ``{task, base?, dryRun?, scope?}`` starts a run that ends in a draft pull request
when the host's gate passes (a dry run ends graded, with the pull request it would open, stage 173) (``agent_runtime/admin_run.py``), and answers 202 with the job. ``GET
/agent/admin/changes`` lists the caller's jobs, with what a change is proposed to here (``about``).
``GET /agent/admin/changes/<id>`` reads one and ``DELETE`` forgets one that proposed nothing (stage 347).
``GET /agent/admin/changes/<id>/events?after=n`` is the run's live timeline (stage 174).
``POST /agent/admin/changes/<id>/messages`` ``{text}`` continues a finished run (stage 175), or is heard
by one under way (stage 348); either can come as a form with ``files`` that go along (stage 358). ``POST
/agent/admin/changes/<id>/stop`` stops one (stage 175). ``POST /agent/admin/changes/<id>/open`` opens
a graded dry run as it stands (stage 176), or puts it on the pull request the change has. ``GET
/agent/admin/changes/<id>/pull`` is what GitHub says of that one now, and ``.../pull/checks/<check>``
what one of its checks printed of its failure (stage 357).

``/agent/admin/changes/<id>/try`` is a second agent, started from the run's change so an admin can use
it before anyone merges it (stage 345, ``agent_runtime/admin_try.py``): ``POST`` starts it, ``GET`` says
where it stands and ``DELETE`` ends it. The page opens on it through ``.../try/agent/<path>``, which
passes a request on to the changed agent and brings its answer back. ``.../try/page/<name>`` is a file
of the page as the change has it, where the change is to the page (stage 349).
``GET /agent/admin/changes/<id>/pictures/<name>`` is what the page looked like when the engine opened it
(stage 350).

``GET /agent/admin/github`` says whether the caller has connected their own GitHub account, ``POST
/agent/admin/github/start`` ``{redirect}`` answers the GitHub address that connects it, ``POST
/agent/admin/github/finish`` ``{code, state}`` is posted by the page when GitHub sends the browser
back, and ``DELETE /agent/admin/github`` forgets it (stage 207). A connected admin's pull requests are
opened as them (``agent_runtime/github_link.py``).

Who may: a signed-in admin (role 2 or lower) in token mode; in dev mode an I-GUIDE account with the
admin role, or the configured API key (stage 172); the developer in local mode. Never demo mode. The caller is decided in
``api/server.py`` (``_admin_mode_caller``), which this blueprint is handed, as the other blueprints
are handed theirs.
"""
from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional, Tuple

from flask import Blueprint, Response, jsonify, request, send_file

Caller = Callable[[], Tuple[Optional[str], Any]]


def _said() -> Tuple[Dict[str, Any], List[Any]]:
    """What the request says, and the files that came with it: JSON, or a form when there are files."""
    if request.files:
        return request.form.to_dict(), request.files.getlist("files")
    return request.get_json(silent=True) or {}, []


def make_blueprint(caller: Caller) -> Blueprint:
    from agent_runtime import admin_run

    bp = Blueprint("admin_changes", __name__)

    @bp.route("/agent/admin/changes", methods=["GET", "POST"])
    def changes():
        owner, refused = caller()
        if refused is not None:
            return refused
        if request.method == "GET":
            return jsonify({"jobs": admin_run.list_jobs(owner), "about": admin_run.about()})
        data, files = _said()
        try:
            job = admin_run.start(str(data.get("task") or ""), owner, base=str(data.get("base") or ""), files=files,
                                  dry_run=str(data.get("dryRun")).lower() == "true",
                                  scope=str(data.get("scope") or ""))
        except admin_run.AdminRunError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(job), 202

    @bp.route("/agent/admin/changes/<job_id>", methods=["GET", "DELETE"])
    def change(job_id):
        owner, refused = caller()
        if refused is not None:
            return refused
        if request.method == "DELETE":
            from agent_runtime import admin_try

            try:
                gone = admin_run.forget(job_id, owner)
            except admin_run.AdminRunConflict as exc:
                return jsonify({"error": str(exc)}), 409
            if gone:
                admin_try.stop(job_id, owner)
            return (jsonify({"deleted": job_id}), 200) if gone else (jsonify({"error": "no such job"}), 404)
        record = admin_run.get(job_id, owner)
        if record is None:
            return jsonify({"error": "no such job"}), 404
        return jsonify(record)

    @bp.route("/agent/admin/changes/<job_id>/events", methods=["GET"])
    def change_events(job_id):
        """The run's timeline after event ``after`` (stage 174), with the job's state, so a reader
        polls one route while the run goes and stops when ``done``."""
        owner, refused = caller()
        if refused is not None:
            return refused
        try:
            after = max(0, int(request.args.get("after") or 0))
        except ValueError:
            return jsonify({"error": "after must be a number"}), 400
        found = admin_run.events(job_id, owner, after)
        if found is None:
            return jsonify({"error": "no such job"}), 404
        record = admin_run.get(job_id, owner) or {}
        return jsonify({"events": found, "state": record.get("state"),
                        "done": record.get("state") in admin_run.FINAL_STATES})

    @bp.route("/agent/admin/changes/<job_id>/messages", methods=["POST"])
    def change_message(job_id):
        """The admin's next message. A run under way hears it as it works (stage 348); on a finished one
        the engine continues the same change and it is graded again (stage 175)."""
        owner, refused = caller()
        if refused is not None:
            return refused
        data, files = _said()
        try:
            job = admin_run.follow_up(job_id, owner, str(data.get("text") or ""), files=files)
        except admin_run.AdminRunError as exc:
            return jsonify({"error": str(exc)}), 409 if isinstance(exc, admin_run.AdminRunConflict) else 400
        if job is None:
            return jsonify({"error": "no such job"}), 404
        job.pop("diff", None)
        return jsonify(job), 202

    @bp.route("/agent/admin/changes/<job_id>/open", methods=["POST"])
    def change_open(job_id):
        """Open a graded dry run as a draft pull request, exactly as graded (stage 176)."""
        owner, refused = caller()
        if refused is not None:
            return refused
        try:
            job = admin_run.open_graded(job_id, owner)
        except admin_run.AdminRunError as exc:
            return jsonify({"error": str(exc)}), 409 if isinstance(exc, admin_run.AdminRunConflict) else 400
        if job is None:
            return jsonify({"error": "no such job"}), 404
        job.pop("diff", None)
        return jsonify(job), 202

    @bp.route("/agent/admin/changes/<job_id>/pull", methods=["GET"])
    def change_pull(job_id):
        """The change's pull request as GitHub has it: open or not, its checks there, what was said (stage 357)."""
        from agent_runtime import admin_pull

        owner, refused = caller()
        if refused is not None:
            return refused
        try:
            found = admin_pull.look(job_id, owner)
        except admin_run.AdminRunError as exc:
            return jsonify({"error": str(exc)}), 409 if isinstance(exc, admin_run.AdminRunConflict) else 502
        return jsonify(found) if found is not None else (jsonify({"error": "no such job"}), 404)

    @bp.route("/agent/admin/changes/<job_id>/pull/checks/<int:check>", methods=["GET"])
    def change_pull_check(job_id, check):
        """What a check on the pull request printed of its failure: ``{text}`` (stage 357)."""
        from agent_runtime import admin_pull

        owner, refused = caller()
        if refused is not None:
            return refused
        try:
            text = admin_pull.printed(job_id, owner, check)
        except admin_run.AdminRunError as exc:
            return jsonify({"error": str(exc)}), 409 if isinstance(exc, admin_run.AdminRunConflict) else 502
        return jsonify({"text": text}) if text is not None else (jsonify({"error": "no such check"}), 404)

    @bp.route("/agent/admin/changes/<job_id>/stop", methods=["POST"])
    def change_stop(job_id):
        """End a run that is under way; what it wrote is kept (stage 175)."""
        owner, refused = caller()
        if refused is not None:
            return refused
        answer = admin_run.stop(job_id, owner)
        if answer is None:
            return jsonify({"error": "no such job"}), 404
        if answer != "stopping":
            return jsonify({"error": "there is nothing to stop: the run has ended, or it is opening "
                                     "its pull request"}), 409
        return jsonify({"state": "stopping"}), 202

    @bp.route("/agent/admin/changes/<job_id>/pictures/<name>", methods=["GET"])
    def change_picture(job_id, name):
        """What the page looked like when the engine opened it (stage 350)."""
        owner, refused = caller()
        if refused is not None:
            return refused
        path = admin_run.picture(job_id, owner, name)
        if path is None:
            return jsonify({"error": "no such picture"}), 404
        return send_file(path, max_age=3600)

    @bp.route("/agent/admin/changes/<job_id>/try", methods=["GET", "POST", "DELETE"])
    def change_try(job_id):
        """A second agent made from this run's change (stage 345)."""
        from agent_runtime import admin_try

        owner, refused = caller()
        if refused is not None:
            return refused
        act = {"POST": admin_try.start, "DELETE": admin_try.stop}.get(request.method, admin_try.view)
        try:
            answer = act(job_id, owner)
        except admin_run.AdminRunConflict as exc:
            return jsonify({"error": str(exc)}), 409
        if answer is None:
            return jsonify({"error": "no such job"}), 404
        response = jsonify(answer)
        may_read = admin_try.files_pass(job_id, owner)
        if may_read:
            response.set_cookie("iguide_try", may_read, max_age=admin_try.LIFE_S, httponly=True, samesite="Strict",
                                path=f"/agent/admin/changes/{job_id}/try/")
        return response, 202 if request.method == "POST" else 200

    @bp.route("/agent/admin/changes/<job_id>/try/page/<path:name>", methods=["GET"])
    def change_try_page(job_id, name):
        """A file of the page as the change has it. The page itself is data here (``page.json``), and
        what is opened from its address runs nothing: it is unreviewed code, on this origin."""
        from agent_runtime import admin_try

        owner, refused = caller()
        if refused is not None:
            return refused
        path = admin_try.page_file(job_id, owner, name)
        if path is None:
            return jsonify({"error": "the changed page has no such file, or it is not open now"}), 404
        response = send_file(path, max_age=0)
        response.headers.extend(admin_try._HELD)
        return response

    @bp.route("/agent/admin/changes/<job_id>/try/<path:rest>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def change_try_relay(job_id, rest):
        """One request of the page that is open on the changed agent, passed on to it."""
        from agent_runtime import admin_try

        owner, refused = caller()
        if refused is not None and request.method == "GET" and rest.startswith("agent/files/"):
            owner = admin_try.owner_by_pass(job_id, request.cookies.get("iguide_try") or "")
            refused = None if owner else refused
        if refused is not None:
            return refused
        answer = admin_try.relay(job_id, owner, request.method, rest, request.query_string.decode("latin-1"),
                                 dict(request.headers), request.get_data())
        if answer is None:
            return jsonify({"error": "this change is not being tried now; start it again from its run"}), 409
        status, headers, chunks = answer
        return Response(chunks, status=status, headers=headers)

    @bp.route("/agent/admin/github", methods=["GET", "DELETE"])
    def github_account():
        from agent_runtime import github_link

        owner, refused = caller()
        if refused is not None:
            return refused
        if request.method == "DELETE":
            return jsonify(github_link.unlink(owner))
        # Whether a pull request still opens for an admin who connects nothing (the shared token).
        shared = bool((os.getenv(admin_run.TOKEN_ENV) or "").strip())
        return jsonify({**github_link.status(owner), "sharedToken": shared})

    @bp.route("/agent/admin/github/start", methods=["POST"])
    def github_start():
        from agent_runtime import github_link

        owner, refused = caller()
        if refused is not None:
            return refused
        data = request.get_json(silent=True) or {}
        try:
            return jsonify({"url": github_link.start(owner, str(data.get("redirect") or ""))})
        except github_link.GitHubLinkError as exc:
            return jsonify({"error": str(exc)}), 400

    @bp.route("/agent/admin/github/finish", methods=["POST"])
    def github_finish():
        from agent_runtime import github_link

        owner, refused = caller()
        if refused is not None:
            return refused
        data = request.get_json(silent=True) or {}
        try:
            return jsonify(github_link.finish(owner, str(data.get("code") or ""),
                                              str(data.get("state") or "")))
        except github_link.GitHubLinkError as exc:
            return jsonify({"error": str(exc)}), 400

    return bp
