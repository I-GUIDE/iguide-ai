"""The gateway's front (G3a): sign-in at the edge, the turn forwarded, the stream relayed.

The frontend's endpoints, bodies and SSE events do not change (plan, "What moves out of the
agent"). The front answers one route itself and forwards every other one:

``POST /agent/chat/stream``
    The front decides who the caller is, with the agent's own functions (``api.server``: sign-in,
    the API-key gate, the daily credit limit), so every refusal is byte-for-byte what the agent
    answers today. It then decides the switches only the edge can decide:

    - ``chatOnly``: the body, a key in ``AGENT_CHAT_ONLY_KEYS``, or a source in
      ``AGENT_CHAT_ONLY_SOURCES``, read from the request the front received.
    - ``createMode``: kept only from the user's own request body, and only for a signed-in user
      or in local mode. It is dropped on a chat-only turn and on a service-key call (agreed with
      the Phase 2 session).
    - ``mapState``: cleaned by ``map_control.requested``, and dropped on a chat-only turn.

    It forwards the turn to the agent's internal route (``api/internal_routes.py``) with the
    principal it resolved, and relays the stream unbuffered: each chunk read is written before the
    next is read. The turn's first event names its id, which the front records with the caller
    (``gateway/turns.py``), so the model proxy attributes the turn's calls by the gateway's own
    sign-in.

Every other route (``/agent/*``, ``/query``, ``/query/batch``)
    Forwarded unchanged, credentials included, so the agent decides them exactly as today. Storage
    moves to the gateway in G3b; until then these are the agent's.

``GET /health`` is the front's own.

The agent's helpers are imported from where they live (``api.server``), so the front and the agent
cannot disagree about a caller. G3e moves them into the gateway. Settings: ``AGENT_GATEWAY_AGENT_URL``
(where the agent listens, default ``http://127.0.0.1:5002``) and ``AGENT_GATEWAY_TOKEN`` (shared
with the agent; it enables the internal route there).

Run it: ``python -m gateway.front`` (loopback, port 5080), in front of an agent started with the same
``AGENT_GATEWAY_TOKEN``.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, Iterator, Optional

import requests
from flask import Flask, Response, jsonify, request, stream_with_context

logger = logging.getLogger("gateway.front")

AGENT_URL_ENV = "AGENT_GATEWAY_AGENT_URL"
DEFAULT_AGENT_URL = "http://127.0.0.1:5002"
DEFAULT_PORT = 5080

# Hop-by-hop headers (RFC 9110 7.6.1) are the connection's, never forwarded.
_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
        "transfer-encoding", "upgrade", "host", "content-length"}

app = Flask(__name__)


def _install_cors() -> None:
    """CORS on the one route the front answers itself, with the agent's own origins. Forwarded
    routes keep the agent's headers as they come back, so nothing is sent twice."""
    from flask_cors import CORS

    CORS(app, resources={r"/agent/chat/stream": {"origins": _agent()._cors_origins()}})


def _agent_url() -> str:
    return (os.getenv(AGENT_URL_ENV) or DEFAULT_AGENT_URL).rstrip("/")


def _agent():
    """The agent's request helpers (``api.server``), imported on first use."""
    from api import server as agent_api

    return agent_api


def _session() -> requests.Session:
    s = requests.Session()
    s.trust_env = False      # the agent is on the internal network; no proxy, no .netrc
    return s


_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}


def _sse_error(payload: Dict[str, Any]) -> Response:
    """An SSE response holding one ``error`` event, exactly as the agent answers these."""
    agent_api = _agent()

    def one():
        yield agent_api._sse_event("error", payload)

    return Response(stream_with_context(one()), mimetype="text/event-stream", headers=_SSE_HEADERS)


def decide_turn(data: Dict[str, Any], user: Any) -> Dict[str, Any]:
    """The body the agent receives: ``chatOnly``, ``createMode`` and ``mapState`` decided here."""
    from agent_runtime import create_mode, deployment_mode, map_control

    agent_api = _agent()
    out = dict(data)
    chat_only = bool(agent_api._request_chat_only(data))
    service_key = bool(agent_api._service_key_presented())
    wants_create = create_mode.requested(data)
    for key in ("chatOnly", "chat_only", "createMode", "create_mode", "mapState", "map_state"):
        out.pop(key, None)
    out["chatOnly"] = chat_only
    if wants_create and not chat_only and not service_key and (
            user is not None or deployment_mode.is_local()):
        out["createMode"] = True
    if not chat_only:
        layers = map_control.requested(data)
        if layers is not None:
            out["mapState"] = {"layers": layers}
    return out


def principal_header(user: Any) -> str:
    if user is None:
        return "null"
    return json.dumps({"id": str(user.id), "role": int(user.role)})


def _turn_id_in(buf: bytes) -> Optional[str]:
    """The id in the stream's ``turn`` event, once its block has fully arrived."""
    text = buf.decode("utf-8", errors="replace")
    for block in text.split("\n\n")[:-1]:
        lines = block.splitlines()
        if any(ln.strip() == "event: turn" for ln in lines):
            for ln in lines:
                if ln.startswith("data:"):
                    try:
                        return str(json.loads(ln[5:].strip()).get("turn_id") or "") or None
                    except ValueError:
                        return None
    return None


@app.route("/agent/chat/stream", methods=["POST"])
def chat_stream():
    from agent_runtime import identity

    agent_api = _agent()
    # The same order as the agent's route: identity first, then the key, then the limit.
    try:
        user = agent_api._require_user()
    except identity.IdentityError as exc:
        return agent_api._identity_error_response(exc)
    try:
        agent_api._require_agent_chat_api_key(user)
    except PermissionError as exc:
        return jsonify({"error": str(exc)}), 403
    except RuntimeError:
        return jsonify({"error": "Server misconfiguration: API key not set"}), 500
    data = request.get_json(silent=True) or {}
    query = data.get("userQuery") if data.get("userQuery") is not None else data.get("user_input")
    if str(query or "").strip():
        refusal = agent_api._daily_limit_refusal(user)
        if refusal:
            return _sse_error(refusal)
    # (A missing query is the agent's to answer, so its message stays exactly its own.)
    body = decide_turn(data, user)
    headers = {"Content-Type": "application/json",
               "X-Iguide-Gateway-Token": (os.getenv("AGENT_GATEWAY_TOKEN") or "").strip(),
               "X-Iguide-Principal": principal_header(user)}
    if request.headers.get("Origin"):
        headers["Origin"] = request.headers["Origin"]
    try:
        upstream = _session().post(f"{_agent_url()}/internal/agent/chat/stream",
                                   data=json.dumps(body), headers=headers, stream=True,
                                   timeout=(10, None))
    except requests.RequestException as exc:
        logger.error("agent unreachable: %s", exc)
        return jsonify({"error": "The agent is not reachable right now."}), 502
    # The agent's CORS headers are dropped here; the front's own CORS adds them once.
    out_headers = [(k, v) for k, v in upstream.raw.headers.items()
                   if k.lower() not in _HOP and not k.lower().startswith("access-control-")]

    def relay() -> Iterator[bytes]:
        seen = b""
        registered = False
        try:
            for chunk in upstream.iter_content(chunk_size=None):
                if not chunk:
                    continue
                yield chunk
                if not registered:
                    seen += chunk
                    turn = _turn_id_in(seen)
                    if turn or len(seen) > 65536:
                        registered = True
                        if turn:
                            from gateway import turns

                            turns.register(turn, user)
        finally:
            upstream.close()

    return Response(stream_with_context(relay()), status=upstream.status_code,
                    headers=out_headers)


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"service": "gateway", "status": "healthy"})


@app.route("/agent/<path:rest>", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
@app.route("/query", methods=["POST", "OPTIONS"], defaults={"rest": None})
@app.route("/query/batch", methods=["POST", "OPTIONS"], defaults={"rest": None})
def forward(rest: Optional[str]):
    """Any other public route, passed to the agent unchanged and streamed back."""
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP}
    # The agent reads the caller's address for the chat-only sources rule; keep the one nginx set,
    # or name the caller the front saw, never the front itself.
    headers["X-Real-IP"] = request.headers.get("X-Real-IP") or (request.remote_addr or "")
    try:
        upstream = _session().request(
            request.method, f"{_agent_url()}{request.full_path.rstrip('?')}", headers=headers,
            data=request.get_data(), stream=True, allow_redirects=False, timeout=(10, None))
    except requests.RequestException as exc:
        logger.error("agent unreachable: %s", exc)
        return jsonify({"error": "The agent is not reachable right now."}), 502
    out_headers = [(k, v) for k, v in upstream.raw.headers.items() if k.lower() not in _HOP]

    def body() -> Iterator[bytes]:
        try:
            # Raw bytes: a compressed body stays compressed, with its own Content-Encoding.
            for chunk in upstream.raw.stream(65536, decode_content=False):
                yield chunk
        finally:
            upstream.close()

    return Response(stream_with_context(body()), status=upstream.status_code, headers=out_headers)


def main(argv: Optional[list] = None) -> None:
    import argparse

    from agent_runtime.executor_factory import load_env

    load_env()
    parser = argparse.ArgumentParser(prog="python -m gateway.front",
                                     description="The gateway's front (G3a).")
    parser.add_argument("--host", default=os.getenv("GATEWAY_HOST") or "127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.getenv("GATEWAY_PORT") or DEFAULT_PORT))
    args = parser.parse_args(argv)
    logging.basicConfig(level=os.getenv("LOG_LEVEL") or "INFO")
    if not (os.getenv("AGENT_GATEWAY_TOKEN") or "").strip():
        raise SystemExit("AGENT_GATEWAY_TOKEN is required: the agent's internal route needs it")
    logger.info("gateway front on %s:%s, agent at %s", args.host, args.port, _agent_url())
    app.run(host=args.host, port=args.port, threaded=True)


_install_cors()

__all__ = ["app", "decide_turn", "principal_header", "main"]
