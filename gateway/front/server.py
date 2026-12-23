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
    - A plugin's request fields (the map's ``mapState``): every spelling a loaded plugin declares
      is stripped, and what the plugins' ``read_request`` returns is forwarded, except on a
      chat-only turn (stage 151). The front names no plugin's field.

    It forwards the turn to the agent's internal route (``api/internal_routes.py``) with the
    principal it resolved, and relays the stream unbuffered: each chunk read is written before the
    next is read. The turn's first event names its id, which the front records with the caller
    (``gateway/turns.py``), so the model proxy attributes the turn's calls by the gateway's own
    sign-in.

    A turn whose page may leave it and come back (``turnKey``, ``gateway/turn_jobs.py``) is the
    front's job: the relay runs to its end whoever reads, and the front answers
    ``/agent/chat/turns``. The agent is never told the key.

Storage (G3b, ``AGENT_GATEWAY_STORAGE=1``)
    Conversations, traces, file upload and download, examples and the admin usage routes are
    answered here, by the agent's own view functions (taken from ``api.server``'s URL map, so a
    route added there is answered here too). They read and write the same stores the agent does:
    the conversation store, and the file store's volume, which both containers mount. With storage
    on, the front also loads the turn's conversation, after the agent's own ownership check, and
    pushes the history into the turn (``gatewayMemory``). The agent leaves the two writes it would
    have made and sends them back as the stream's last event, which the front writes and does not
    relay (``api/internal_routes.py``). With the flag unset these routes are forwarded, as in G3a.
    When the user edits an earlier message (``rewindTo``), the agent says first that it has cut its
    own stores, and the front then cuts the stored conversation (stage 340). The agent's word is only
    the moment: which conversation, and how many turns stay, are the front's own.

Answer checks (G3c, ``AGENT_GATEWAY_CHECKS=1``)
    The relayed stream passes through ``gateway/checks.py``. The final answer is judged against the
    gateway's own records (its chat-only decision, the map layers it relayed, the code runs its
    service started), and a correction is appended in the agent's one banner when a claim has no
    record behind it. The stored answer (G3b) gets the same correction.

Every other route (``/agent/*``, ``/query``, ``/query/batch``)
    Forwarded unchanged, credentials included, so the agent decides them exactly as today. With sign-in
    for every route (below) the caller's platform sign-in is not among them.

Sign-in for every route (G3d, ``AGENT_GATEWAY_SIGNIN=1``)
    The front signs the caller in on forwarded routes too, with the agent's own ``_require_user``,
    and sends the result (a user, nobody, or the refusal) with the gateway's token. The agent
    believes it and verifies no token, so it needs no signing secret. ``/agent/whoami`` reports on
    the token itself, so the front answers it. The API-key gate stays where each route runs it.
    The token stops here (``_without_sign_in``): it can act as its user anywhere on the platform.

A user's JupyterHub (stage 362, with the hub's address and ``AGENT_PLATFORM_JUPYTER_AUTH=jwt`` here)
    What the agent gets instead, for the hub, is a ticket with each request of a signed-in caller. It asks
    the front with it for the user's own hub token when a hub tool needs one (``gateway/hub_tokens.py``).

Admins' GitHub accounts (stage 359, with sign-in on and the GitHub App's settings here)
    The front answers ``/agent/admin/github`` and keeps the accounts, so the agent holds neither the App's
    secret nor the key they are sealed with. An admin's account goes to the agent with their own requests, and
    only with those that may push, open or read a pull request (``_WITH_ACCOUNT``).

An agent per user (stage 277, ``AGENT_GATEWAY_AGENT_PER_USER=1``, needs ``AGENT_GATEWAY_SIGNIN=1``)
    A signed-in caller's turn and forwarded routes go to that user's own agent, started and
    reclaimed by ``gateway/agent_pool.py``. A caller the front cannot name goes to the shared agent, and
    so does admin mode, whose runs outlive a request.

``GET /health`` is the front's own.

Sign-in and the request rules live in the gateway since G3e (``gateway/signin.py``,
``gateway/request_contract.py``); the agent imports them back, so the front and the agent cannot
disagree about a caller. The route functions the front answers for storage are still the agent's,
taken from its URL map. Settings: ``AGENT_GATEWAY_AGENT_URL``
(where the agent listens, default ``http://127.0.0.1:5002``) and ``AGENT_GATEWAY_TOKEN`` (shared
with the agent; it enables the internal route there).

Run it: ``python -m gateway.front`` (loopback, port 5080), in front of an agent started with the same
``AGENT_GATEWAY_TOKEN``.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from contextlib import ExitStack
from typing import Any, Callable, Dict, Iterator, Optional

import requests
from flask import Flask, Response, jsonify, request, stream_with_context

from gateway import agent_pool, checks, hub_tokens, pause, request_contract, signin, turn_jobs

logger = logging.getLogger("gateway.front")

AGENT_URL_ENV = "AGENT_GATEWAY_AGENT_URL"
DEFAULT_AGENT_URL = "http://127.0.0.1:5002"
DEFAULT_PORT = 5080
STORAGE_ENV = "AGENT_GATEWAY_STORAGE"
# The agent's routes the front answers when storage is on (G3b): every rule under these prefixes.
STORAGE_PREFIXES = ("/agent/conversations", "/agent/files", "/agent/examples",
                    "/agent/admin/users")
SIGNIN_ENV = "AGENT_GATEWAY_SIGNIN"
# With sign-in on (G3d), identity routes the front answers itself, as it answers storage.
SIGNIN_ROUTES = ("/agent/whoami", "/agent/access/requests", "/agent/admin/people")
ACCOUNT_PREFIX = "/agent/admin/github"
_WITH_ACCOUNT = re.compile(r"POST admin/changes(/\w+/\w+)?|GET admin/changes/\w+/pull(/.*)?")
MEMORY_KEY = "gatewayMemory"            # api/internal_routes.MEMORY_KEY
RECORD_EVENT = "gateway_turn_record"    # api/internal_routes.RECORD_EVENT
_RECORD_MARK = ("event: " + RECORD_EVENT + "\n").encode()
REWOUND_EVENT = "gateway_turn_rewound"  # api/internal_routes.REWOUND_EVENT
_REWOUND_MARK = ("event: " + REWOUND_EVENT + "\n").encode()

# Hop-by-hop headers (RFC 9110 7.6.1) are the connection's, never forwarded.
_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
        "transfer-encoding", "upgrade", "host", "content-length"}

_OWN_HEADERS = {"x-iguide-gateway-token", "x-iguide-principal", "x-iguide-github", "x-iguide-hub"}

# The cookies that the agent sets itself, and reads (api/admin_routes.py).
_AGENT_COOKIES = {"iguide_try"}

app = Flask(__name__)
request_contract.limit_bodies(app)


def _install_cors() -> None:
    """CORS on the one route the front answers itself, with the agent's own origins. Forwarded
    routes keep the agent's headers as they come back, so nothing is sent twice."""
    from flask_cors import CORS

    origins = request_contract.cors_allowed_origins()
    resources = {r"/agent/chat/stream": {"origins": origins}, r"/agent/chat/turns(/.*)?$": {"origins": origins}}
    # The storage routes too, for when the front answers them. A forwarded response already
    # carries the agent's headers, and flask_cors leaves a response that has them alone.
    for prefix in (*STORAGE_PREFIXES, ACCOUNT_PREFIX):
        resources[prefix + r"(/.*)?$"] = {"origins": origins}
    for route in SIGNIN_ROUTES:
        resources[route] = {"origins": origins}
    # With credentials, as the agent's own routes have them (api/server.py): the platform's pages
    # send their session cookie.
    CORS(app, resources=resources, supports_credentials=True)


def storage_enabled() -> bool:
    return (os.getenv(STORAGE_ENV) or "").strip().lower() in {"1", "true", "yes", "on"}


def signin_enabled() -> bool:
    return (os.getenv(SIGNIN_ENV) or "").strip().lower() in {"1", "true", "yes", "on"}


def accounts_enabled() -> bool:
    from agent_runtime import github_link

    return signin_enabled() and github_link.available()


def _agent_url() -> str:
    return (os.getenv(AGENT_URL_ENV) or DEFAULT_AGENT_URL).rstrip("/")


_BUSY = {"error": "Every agent is busy right now. Try again in a minute."}
_UNREACHABLE = {"error": "The agent is not reachable right now."}


def _user_agent_url(user: Any, stack: ExitStack, *, turn: bool):
    """``(url, refusal)``: the agent a request goes to. The user's own when the pool is on and the
    front named the caller (a turn is held in flight until ``stack`` closes); otherwise the shared
    agent."""
    if user is None or not agent_pool.enabled():
        return _agent_url(), None
    try:
        p = agent_pool.pool()
        if turn:
            return stack.enter_context(p.lease(str(user.id))), None
        return p.url_for(str(user.id)), None
    except agent_pool.PoolFull:
        return None, (jsonify(_BUSY), 503)
    except agent_pool.StartFailed as exc:
        logger.error("the user's agent could not start: %s", exc)
        return None, (jsonify(_UNREACHABLE), 502)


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

    def one():
        yield request_contract._sse_event("error", payload)

    return Response(stream_with_context(one()), mimetype="text/event-stream", headers=_SSE_HEADERS)


def decide_turn(data: Dict[str, Any], user: Any) -> Dict[str, Any]:
    """The body the agent receives: ``chatOnly``, ``createMode`` and ``mapState`` decided here."""
    from agent_runtime import create_mode, deployment_mode, plugins

    out = dict(data)
    chat_only = bool(signin._request_chat_only(data))
    service_key = bool(signin._service_key_presented())
    wants_create = create_mode.requested(data)
    # gatewayMemory is the front's alone: a client's own copy would put words in the user's past.
    registry = plugins.registry()
    for key in ("chatOnly", "chat_only", "createMode", "create_mode", MEMORY_KEY,
                *turn_jobs.FIELDS, *registry.request_fields()):
        out.pop(key, None)
    out["chatOnly"] = chat_only
    if wants_create and not chat_only and not service_key and (
            user is not None or deployment_mode.is_local()):
        out["createMode"] = True
    if not chat_only:
        out.update(registry.read_request(data))
    return out


def principal_header(user: Any) -> str:
    if user is None:
        return "null"
    return json.dumps({"id": str(user.id), "role": int(user.role)})


def _without_sign_in(headers: Dict[str, str]) -> None:
    """Take the caller's platform sign-in out of what goes to the agent: every cookie that is not the
    agent's own (the platform's refresh token is one too), and a JWT as the Bearer. A key stays, for the
    agent's key gate."""
    kept = [c.strip() for c in headers.pop("Cookie", "").split(";") if c.partition("=")[0].strip() in _AGENT_COOKIES]
    if kept:
        headers["Cookie"] = "; ".join(kept)
    if headers.get("Authorization", "").count(".") == 2:
        del headers["Authorization"]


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


_NOT_YOURS = {"error": "No conversation found for that id.", "reason": "not_your_conversation"}


def load_history(data: Dict[str, Any], user: Any):
    """``(gatewayMemory, body_changes, refusal)`` for a turn, when storage is on.

    The agent's own steps, in its order: ``_assert_chat_memory_owner`` (a refusal is the agent's
    SSE frame, word for word), then the load the service would make (``memoryId or threadId``, or
    a new conversation when the turn named neither). A store that cannot be read for the ownership
    check turns persistence off for the turn, as the agent does. A load that fails is passed on as
    ``loadError``, so the agent warns and falls back to in-process memory exactly as when its own
    load fails."""
    from agent_runtime import identity
    from rag_pipeline import memory_module

    try:
        normalized = request_contract._normalize_agent_chat_request(data)
    except Exception:  # noqa: BLE001 - a malformed request is the agent's to answer
        return None, {}, None
    if not normalized.get("use_persistent_memory"):
        return None, {}, None
    token = identity.set_user(user)
    try:
        try:
            request_contract._assert_chat_memory_owner(normalized)
        except memory_module.MemoryAccessDenied:
            return None, {}, _NOT_YOURS
        if not normalized.get("use_persistent_memory"):
            return None, {"usePersistentMemory": False}, None
        memory_id = normalized.get("memory_id") or normalized.get("thread_id")
        try:
            if not memory_id:
                memory_id = memory_module.create_memory(
                    normalized.get("conversation_name") or "agent-chat")
            doc = memory_module.get_or_create_memory(memory_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Conversation %s could not be loaded: %s", memory_id, exc)
            return {"memoryId": normalized.get("memory_id"), "loadError": str(exc)}, {}, None
        # "checked": the id whose ownership the front just asserted, so the agent does not read
        # the store to assert it again (G3d: it holds no credential for that store).
        memory = {"memoryId": memory_id, "history": list((doc or {}).get("chat_history") or []),
                  "checked": normalized.get("memory_id") or normalized.get("thread_id")}
        if normalized.get("rewind_to") is not None:
            memory["rewindTo"] = normalized["rewind_to"]     # cut here once the agent has (340)
        return memory, {}, None
    finally:
        identity.reset_user(token)


def cut_history(memory: Dict[str, Any]) -> bool:
    """Keep the stored conversation's first ``rewindTo`` turns: the user edited an earlier message
    and the agent has cut its own stores. False when the store refused; ``write_record`` then tries
    again, because a turn appended to an uncut history would bring the dropped ones back."""
    from rag_pipeline import memory_module

    try:
        memory_module.truncate_memory(memory["memoryId"], memory["rewindTo"])
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Conversation %s could not be rewound: %s", memory["memoryId"], exc)
        return False


def _after_rewound(chunks: Iterator[bytes], cut: Callable[[], None]) -> Iterator[bytes]:
    """``chunks`` without the agent's ``gateway_turn_rewound`` event; ``cut`` runs when it comes.
    It is the stream's first event or there is none, so nothing after the start is held back."""
    head: Optional[bytes] = b""
    for chunk in chunks:
        if head is None:
            yield chunk
            continue
        head += chunk
        if head.startswith(_REWOUND_MARK):
            if b"\n\n" not in head:
                continue
            cut()
            head = head.partition(b"\n\n")[2]
        elif _REWOUND_MARK.startswith(head):
            continue
        if head:
            yield head
        head = None
    if head:
        yield head


def write_record(record: Dict[str, Any], user: Any, memory: Dict[str, Any], *,
                 uncut: bool = False) -> Optional[str]:
    """The turn's two writes, as the agent would have made them. Returns the warning the agent
    would have sent when the conversation write fails; the trace write swallows its own errors
    there too.

    ``memory`` is what the front loaded for the turn. The writes go to that conversation, whose
    ownership it asserted, never to the id in the agent's record (stage 341). ``uncut``: the turn's
    rewind has not reached the store yet."""
    from agent_runtime import identity
    from rag_pipeline import memory_module

    memory_id = memory.get("memoryId")
    if record.get("memory_id") != memory_id:
        logger.warning("The turn's record names a conversation the front did not load")
    if not memory_id:
        return None
    token = identity.set_user(user)
    try:
        if isinstance(record.get("trace"), dict):
            memory_module.save_turn_trace(memory_id, **record["trace"])
        if isinstance(record.get("memory"), dict):
            try:
                if uncut:
                    memory_module.truncate_memory(memory_id, memory["rewindTo"])
                memory_module.update_memory(memory_id, **record["memory"])
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to persist agent chat turn for %s: %s", memory_id, exc)
                return f"persistent_memory_update_failed: {exc}"
    finally:
        identity.reset_user(token)
    return None


def _parse_record(raw: bytes) -> Optional[Dict[str, Any]]:
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if line.startswith("data:"):
            try:
                value = json.loads(line[5:].strip())
            except ValueError:
                return None
            return value if isinstance(value, dict) else None
    return None


def _held_tail(buf: bytes) -> int:
    """How many bytes at the end of ``buf`` could begin the record's marker. Only those are held
    back; a finished event ends in a blank line, which never begins it, so no event waits."""
    for n in range(min(len(buf), len(_RECORD_MARK) - 1), 0, -1):
        if _RECORD_MARK.startswith(buf[-n:]):
            return n
    return 0


@app.route("/agent/chat/stream", methods=["POST"])
def chat_stream():
    from agent_runtime import identity

    # The same order as the agent's route: identity first, then the key, then the limit.
    try:
        user = signin._require_user()
    except identity.IdentityError as exc:
        return signin._identity_error_response(exc)
    try:
        signin._require_agent_chat_api_key(user)
    except PermissionError as exc:
        return jsonify({"error": str(exc)}), 403
    except RuntimeError:
        return jsonify({"error": "Server misconfiguration: API key not set"}), 500
    try:
        data = request_contract._chat_request_body()
        key = turn_jobs.key_in(data)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    query = data.get("userQuery") if data.get("userQuery") is not None else data.get("user_input")
    if str(query or "").strip():
        refusal = request_contract._daily_limit_refusal(user)
        if refusal:
            return _sse_error(refusal)
    # (A missing query is the agent's to answer, so its message stays exactly its own.)
    body = decide_turn(data, user)
    if storage_enabled() and str(query or "").strip():
        memory, changes, refusal = load_history(data, user)
        if refusal:
            return _sse_error(refusal)
        if changes:
            body.pop("use_persistent_memory", None)
            body.update(changes)
        if memory is not None:
            body[MEMORY_KEY] = memory
    headers = {"Content-Type": "application/json",
               "X-Iguide-Gateway-Token": (os.getenv("AGENT_GATEWAY_TOKEN") or "").strip(),
               "X-Iguide-Principal": principal_header(user), **hub_tokens.along(user)}
    if request.headers.get("Origin"):
        headers["Origin"] = request.headers["Origin"]
    lease_stack = ExitStack()   # the user's agent, counted in flight until the response closes
    job = turn_jobs.claim(key, user, data) if key else None
    if job:
        lease_stack.callback(job.drop)          # the turn did not begin: its key is free again
    elif key:
        return turn_jobs.reading(key, user)     # the same request, sent again
    agent_url, refusal = _user_agent_url(user, lease_stack, turn=True)
    if refusal:
        lease_stack.close()
        return refusal
    try:
        upstream = _session().post(f"{agent_url}/internal/agent/chat/stream",
                                   data=json.dumps(body), headers=headers, stream=True,
                                   timeout=(10, None))
    except requests.RequestException as exc:
        lease_stack.close()
        logger.error("agent unreachable: %s", exc)
        return jsonify(_UNREACHABLE), 502
    lease_stack.enter_context(pause.answering())        # until the turn's record is written
    # The agent's CORS headers are dropped here; the front's own CORS adds them once.
    out_headers = [(k, v) for k, v in upstream.raw.headers.items()
                   if k.lower() not in _HOP and not k.lower().startswith("access-control-")]

    judge = None
    if checks.enabled():
        judge = checks.StreamJudge(checks.facts_for(body), request_contract._sse_event)

    memory = body.get(MEMORY_KEY) or {}

    def relay() -> Iterator[bytes]:
        seen = b""
        registered = False
        pending = b""            # bytes held back: at most a partial record marker
        record_raw = None        # from the record's marker to the end of the stream
        uncut = False            # the agent has rewound and the store has not been cut
        chunks = upstream.iter_content(chunk_size=None)

        def cut() -> None:
            nonlocal uncut
            uncut = not cut_history(memory)

        if memory.get("rewindTo") is not None:
            chunks = _after_rewound(chunks, cut)
        try:
            for chunk in chunks:
                if not chunk:
                    continue
                if record_raw is not None:
                    record_raw += chunk
                    continue
                pending += chunk
                at = pending.find(_RECORD_MARK)
                if at >= 0:
                    out, record_raw = pending[:at], pending[at:]
                    pending = b""
                else:
                    keep = _held_tail(pending)
                    out, pending = (pending[:-keep], pending[-keep:]) if keep else (pending, b"")
                if judge is not None:
                    out = judge.feed(out)       # whole events, the final answer judged (G3c)
                if not out:
                    continue
                chunk = out
                yield chunk
                if not registered:
                    seen += chunk
                    turn = _turn_id_in(seen)
                    if turn or len(seen) > 65536:
                        registered = True
                        if turn:
                            from gateway import turns

                            turns.register(turn, user)
            if judge is not None:
                pending = judge.feed(pending) + judge.finish()
            if pending:
                yield pending
            if record_raw is not None:
                record = _parse_record(record_raw)
                if record and judge is not None:
                    # What is stored is what the client was shown.
                    for part in ("memory", "trace"):
                        held = record.get(part)
                        if isinstance(held, dict) and isinstance(held.get("answer"), str):
                            held["answer"] = checks.correct(held["answer"], judge.facts)
                warning = write_record(record, user, memory, uncut=uncut) if record else \
                    "persistent_memory_update_failed: the turn's record was unreadable"
                if warning:
                    # The agent sends this as a warning, which its route words as a status.
                    yield request_contract._sse_event("status", {"status": warning}).encode()
        finally:
            upstream.close()
            lease_stack.close()

    if job and upstream.ok:
        job.run(relay)
        return turn_jobs.reading(key, user)
    response = Response(stream_with_context(relay()), status=upstream.status_code,
                        headers=out_headers)
    # A response whose body is never read never runs relay's finally; this runs either way.
    response.call_on_close(lease_stack.close)
    return response


def _storage_view(view, on=storage_enabled):
    def handler(**kwargs):
        if not on():
            return forward(None)
        return view(**kwargs)

    return handler


def _install_storage_routes() -> None:
    """Every agent route under ``STORAGE_PREFIXES``, answered by the agent's own view function
    when storage is on and forwarded when it is off. Read from the agent's URL map rather than
    listed here, because a list beside the routes drifts from them."""
    agent_api = _agent()
    for rule in agent_api.app.url_map.iter_rules():
        if rule.rule.startswith(STORAGE_PREFIXES):
            kind, on = "storage:", storage_enabled
        elif rule.rule in SIGNIN_ROUTES:
            kind, on = "signin:", signin_enabled      # G3d: who the caller is, said by the front
        elif rule.rule.startswith(ACCOUNT_PREFIX):
            kind, on = "account:", accounts_enabled
        else:
            continue
        methods = sorted((rule.methods or set()) - {"HEAD", "OPTIONS"})
        app.add_url_rule(rule.rule, endpoint=kind + rule.endpoint,
                         view_func=_storage_view(agent_api.app.view_functions[rule.endpoint], on),
                         methods=methods)


@app.route("/health", methods=["GET"])
def health():
    out = {"service": "gateway", "status": "healthy", "turns": {"working": pause.under_way(), "waiting": 0}}
    if agent_pool.enabled():
        out["agent_pool"] = agent_pool.pool().stats()
    return jsonify(out)


@app.route("/agent/<path:rest>", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
@app.route("/query", methods=["POST", "OPTIONS"], defaults={"rest": None})
@app.route("/query/batch", methods=["POST", "OPTIONS"], defaults={"rest": None})
def forward(rest: Optional[str]):
    """Any other public route, passed to the agent unchanged and streamed back."""
    # The gateway's own headers are never a client's to send.
    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in _HOP and k.lower() not in _OWN_HEADERS}
    user = None
    if signin_enabled():
        # G3d: the front signs the caller in, with the agent's own function, and the agent
        # believes the result instead of verifying a token. A refusal is forwarded too, and the
        # agent's route answers it as its own.
        from agent_runtime import deployment_mode, identity
        from api import internal_routes

        try:
            user = signin._require_user()
            principal = principal_header(user)
        except identity.IdentityError as exc:
            principal = internal_routes.refusal_header(exc)
        if not deployment_mode.is_dev():        # there, admin mode reads the token on the agent (stage 172)
            _without_sign_in(headers)
        headers["X-Iguide-Gateway-Token"] = (os.getenv("AGENT_GATEWAY_TOKEN") or "").strip()
        headers["X-Iguide-Principal"] = principal
        headers.update(hub_tokens.along(user))
        if _WITH_ACCOUNT.fullmatch(f"{request.method} {rest}") and accounts_enabled():
            owner, refused = _agent()._admin_mode_caller()
            if refused is None:
                from agent_runtime import github_link

                headers["X-Iguide-Github"] = json.dumps({"owner": owner, "account": github_link.along(owner)})
    # The agent reads the caller's address for the chat-only sources rule; keep the one nginx set,
    # or name the caller the front saw, never the front itself.
    headers["X-Real-IP"] = request.headers.get("X-Real-IP") or (request.remote_addr or "")
    # Admin mode's runs outlive the request that starts them, and a user's own agent is reclaimed when it
    # is idle: the shared agent carries them (stage 353).
    named = None if (rest or "").startswith("admin/") else user
    agent_url, refusal = _user_agent_url(named, ExitStack(), turn=False)
    if refusal:
        return refusal
    try:
        upstream = _session().request(
            request.method, f"{agent_url}{request.full_path.rstrip('?')}", headers=headers,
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


def check_agent_pool() -> None:
    """An agent per user routes by the caller the front signs in, and starts containers it must be
    told how to build. Either missing stops the boot rather than routing everyone to one agent."""
    if not signin_enabled():
        raise SystemExit(f"{agent_pool.ENV}=1 needs {SIGNIN_ENV}=1: the front routes each turn by the "
                         "caller it signs in")
    try:
        agent_pool.DockerLauncher.from_env()
    except ValueError as exc:
        raise SystemExit(f"{agent_pool.ENV}=1: {exc} (AGENT_POOL_IMAGE, AGENT_POOL_NETWORK)") from None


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
    if agent_pool.enabled():
        check_agent_pool()
        p = agent_pool.pool()
        threading.Thread(target=p.fill, name="agent-pool-fill", daemon=True).start()
        agent_pool.start_sweeper(p)
    logger.info("gateway front on %s:%s, agent at %s", args.host, args.port, _agent_url())
    app.run(host=args.host, port=args.port, threaded=True)


_install_cors()
_install_storage_routes()
app.register_blueprint(turn_jobs.make_blueprint())
app.register_blueprint(hub_tokens.make_blueprint())

__all__ = ["app", "decide_turn", "principal_header", "load_history", "cut_history", "write_record",
           "storage_enabled", "STORAGE_ENV", "signin_enabled", "SIGNIN_ENV", "main"]
