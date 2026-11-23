"""The dsh gateway behind ``api/server.py``'s HTTP surface, so the same clients can drive it.

Four routes, the ones ``gis_harness`` and the map UI use, with the same request fields and the
same SSE event names:

* ``GET  /agent/models``                  — liveness, and which model this runtime serves
* ``POST /agent/files/upload``            — multipart ``file`` + ``threadId``
* ``POST /agent/chat/stream``             — ``userQuery``, ``threadId``, ``fileIds``; SSE out
* ``GET  /agent/files/<file_id>/download``

Local mode only: there is no identity here, as in ``AGENT_MODE=local``. The point is to score
the dsh loop with the harness that scores the current one, through the same HTTP API.

    PYTHONPATH=$PWD AGENT_MODE=local AGENT_CODE_EXEC=1 python dsh_proof/http_app.py --port 5056
"""
from __future__ import annotations

import argparse
import json
import queue
import secrets
import threading
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_file


def create_app(gw, *, model: str, provider: str, checks: bool = True) -> Flask:
    """``checks``: compose the answer through the supervisor's own synthesis checks (number
    scan, grounding audit, verdict banner, Sources line) around the dsh turn — see checks.py.
    Off, the dsh loop's answer is returned as it is."""
    app = Flask("dsh_proof")
    llm = None
    if checks:
        from agent_runtime.executor_factory import build_llm

        # The checks' own model calls (the audit) use the same model the loop runs on, as the
        # current stack's synthesis uses the turn's model.
        llm = build_llm(provider=provider, model=model)
    # dsh serializes turns per session; one lock per thread keeps two requests on one
    # conversation from interleaving their tool records on the tool server.
    locks: dict = {}
    locks_guard = threading.Lock()

    def lock_for(thread_id: str) -> threading.Lock:
        with locks_guard:
            return locks.setdefault(thread_id, threading.Lock())

    @app.get("/agent/models")
    def models():
        return jsonify({"default": {"provider": provider, "model": model},
                        "runtime": getattr(gw, "kind", "dsh"),
                        "providers": [{"id": provider, "models": [{"id": model}]}]})

    @app.post("/agent/files/upload")
    def upload():
        thread_id = request.form.get("threadId") or request.form.get("thread_id")
        if not thread_id:
            return jsonify({"error": "threadId is required"}), 400
        files = request.files.getlist("file") or request.files.getlist("files")
        if not files:
            return jsonify({"error": "no file"}), 400
        out = [gw.upload(thread_id, f.filename or "upload.bin", f.read()) for f in files]
        return jsonify({"files": out, "threadId": thread_id})

    @app.get("/agent/files/<file_id>/download")
    def download(file_id: str):
        from agent_runtime import file_store

        try:
            path = file_store.resolve_file_id(file_id)
            record = file_store.require_file_record(file_id)
        except Exception:  # noqa: BLE001 - unknown and unreadable answer the same: 404
            return jsonify({"error": f"unknown file_id {file_id}"}), 404
        return send_file(path, download_name=record.get("filename") or Path(path).name)

    @app.post("/agent/chat/stream")
    def chat_stream():
        body = request.get_json(force=True, silent=True) or {}
        query = body.get("userQuery") or body.get("user_input")
        if not query:
            return jsonify({"error": "userQuery is required"}), 400
        thread_id = body.get("threadId") or body.get("thread_id") or f"auto-thread-{secrets.token_hex(6)}"
        wanted = (body.get("provider"), body.get("model"))
        if all(wanted) and wanted != (provider, model):
            # The SDK fixes the route per runtime (dsh_proof/README.md). Say so instead of
            # answering on a model the caller did not ask for.
            return jsonify({"error": f"this runtime serves {provider}:{model}, not "
                                     f"{wanted[0]}:{wanted[1]}"}), 400
        events: "queue.Queue" = queue.Queue()

        chat_only = bool(body.get("chatOnly"))

        def put(name, data):
            events.put((name, data))

        def sink(item):
            # api/server.py's mapping, for the events the checks emit: usage and the audit's
            # stages become agent_trace rows; a layer the checks' own tools draw goes to the map.
            name, data = str(item.get("event") or ""), item.get("data") or {}
            role = item.get("agent_role") or data.get("role") or ""
            if name == "map_layer":
                put("map_layer", data)
            elif name in ("tool_call", "tool_result", "tool_error"):
                # The Python loop's tools report through LangChain callbacks; api/server.py files
                # them under the peer's category, which for the analysis agent is "analysis".
                put("analysis", {"type": name, "agent": role, "node": item.get("node"),
                                 "detail": data})
            elif name == "llm_usage":
                put("agent_trace", {"type": "llm_usage", "agent": role, "label": "llm_usage",
                                    "detail": data})
            elif name and name != "keepalive":
                put("agent_trace", {"type": name, "agent": role, "node": item.get("node"),
                                    "detail": data})

        def work():
            with lock_for(thread_id):
                try:
                    if not checks:
                        gw.turn(query, thread_id, chat_only=chat_only, emit=put)
                        return
                    from agent_runtime import client_profile
                    from agent_runtime.streaming_trace import trace_context

                    from dsh_proof.checks import run_checked_turn

                    with trace_context(sink, agent_role="analysis_agent", agent_dev=True):
                        token = client_profile.set_chat_only(chat_only)
                        try:
                            if hasattr(gw, "checked_turn"):
                                state = gw.checked_turn(query, thread_id, llm=llm, emit=put,
                                                        chat_only=chat_only)
                            else:
                                state = run_checked_turn(gw, query, thread_id, llm=llm, emit=put,
                                                         chat_only=chat_only)
                        finally:
                            client_profile.reset_chat_only(token)
                    audit = state.get("audit") or {}
                    put("result", {
                        "answer": state.get("final_answer") or state.get("answer") or "",
                        "threadId": thread_id,
                        "verdict": state.get("verdict"),
                        "routeTrace": {"route": f"{getattr(gw, 'kind', 'dsh')}+checks",
                                       "supervisor_actions": state.get("actions"),
                                       "audit_severity": audit.get("severity"),
                                       "dsh_turns": len(state.get("dsh_turns") or [])}})
                except Exception as exc:  # noqa: BLE001 - the stream reports it, as server.py does
                    events.put(("error", {"error": f"{type(exc).__name__}: {exc}"}))
                finally:
                    events.put(None)

        threading.Thread(target=work, daemon=True).start()

        def stream():
            yield "event: status\ndata: " + json.dumps({"status": "dsh turn started"}) + "\n\n"
            while True:
                try:
                    item = events.get(timeout=15)
                except queue.Empty:
                    yield ": keepalive\n\n"
                    continue
                if item is None:
                    return
                name, data = item
                yield f"event: {name}\ndata: {json.dumps(data, default=str)}\n\n"

        return Response(stream(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return app


def main() -> None:
    import logging

    from dsh_proof import gateway, tool_server

    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--port", type=int, default=5056)
    ap.add_argument("--tool-port", type=int, default=18510)
    ap.add_argument("--home", required=True, help="dsh home and work root")
    ap.add_argument("--provider", default="lumen")
    ap.add_argument("--model", default="deepseek-v4-flash")
    ap.add_argument("--loop", default="dsh", choices=("dsh", "python", "own"),
                    help="dsh: the dsh agent loop; python: the single Python loop on LangChain's "
                         "create_agent; own: the agent framework's own loop (code_loop.py) with "
                         "trimmed tool schemas (set AGENT_MODEL_CLIENT=own for the own client)")
    ap.add_argument("--toolset", default="analyze", choices=("analyze", "proof"))
    ap.add_argument("--no-checks", action="store_true",
                    help="return the dsh loop's answer as it is (no audit, verdict or Sources line)")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO)
    if a.loop in ("python", "own"):
        from dsh_proof.python_loop import PythonLoop

        backend = PythonLoop(loop="own", simple_schemas=True) if a.loop == "own" else PythonLoop()
        create_app(backend, model=a.model, provider=a.provider, checks=True).run(
            host="127.0.0.1", port=a.port, threaded=True)
        return
    gw_token, rt_token = secrets.token_hex(16), secrets.token_hex(16)
    srv = tool_server.serve(a.tool_port, gw_token, rt_token, toolset=a.toolset)
    home = Path(a.home)
    gw = gateway.DshGateway(tool_server=f"http://127.0.0.1:{a.tool_port}", gateway_token=gw_token,
                            runtime_token=rt_token, dsh_home=str(home / "dsh-home"),
                            work_root=str(home / "dsh-work"), provider=a.provider, model=a.model,
                            persona="analysis" if a.toolset == "analyze" else None)
    try:
        create_app(gw, model=a.model, provider=a.provider, checks=not a.no_checks).run(
            host="127.0.0.1", port=a.port, threaded=True)
    finally:
        gw.close()
        srv.shutdown()


if __name__ == "__main__":
    main()
