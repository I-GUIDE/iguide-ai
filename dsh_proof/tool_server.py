"""I-GUIDE tool server for the DeepSeek Harness (dsh) proof.

dsh runs the agent loop; this process runs OUR tools — the real ``agent_runtime`` LangChain
tools, unchanged — and answers dsh's bridge plugin (``dsh/iguide-bridge.mjs``) over HTTP.

Two callers, two credentials, and that split is the point of the design:

* the **gateway** (``gateway.py``, standing in for ``api/server.py``) holds ``GATEWAY_TOKEN``. It
  is the only caller that can say who a dsh session belongs to: ``POST /sessions`` binds a dsh
  session id to a user and a conversation key, and ``POST /sessions/<id>/turn`` opens a turn.
* the **dsh runtime** holds ``RUNTIME_TOKEN``. It can list tools and call them, and verify a
  turn, but only for a session the gateway registered. It cannot name a user: the identity a
  tool runs as comes from the registry, never from the call. So a compromised or confused loop
  can at worst run tools inside a conversation that already belongs to the caller.

Each call runs inside the same ContextVars a turn of the current stack binds — the caller
(``identity.set_user``) and the conversation (``file_store.set_session``) — so ownership checks,
file naming and the per-conversation store behave exactly as they do today. Map layers come from
``map_layers.build_map_layers``, the same boundary ``streaming_trace`` sends every tool's layer
through.

The verifier (``POST /sessions/<id>/verify``) is the current supervisor's map check, imported, not
copied: ``_WANTS_MAP_RE``/``_CLAIMS_MAP_RE`` decide whether a map was asked for or claimed,
``_map_delivered_this_turn`` decides whether a layer actually reached it, and
``_MAP_NOT_DELIVERED_OBSERVATION`` is what the model is told. One retry per turn, as in
``supervisor/graph.py``. dsh's ``agent/turn-stopping`` listener calls it and steers with the
observation.

Run: ``PYTHONPATH=<repo> AGENT_MODE=local python dsh_proof/tool_server.py --port 18500``.
"""
from __future__ import annotations

import argparse
import contextvars
import hmac
import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("dsh_proof.tool_server")

# The tools this proof exposes. Everything a "named area → terrain → per-zone numbers → map"
# request needs, with no credential and no upload: TIGERweb for boundaries, USGS 3DEP for
# elevation. Adding a tool is adding its name here; the bridge registers whatever is listed.
EXPOSED = (
    "admin_boundary",
    "dem_for_region",
    "terrain_derivative",
    "zonal_stats_for_raster",
    "inspect_vector",
    "add_map_layer",
    "add_raster_layer",
)

# The subset of JSON Schema dsh validates (packages/core/tools/src/json-schema.ts): anything
# else — anyOf, $ref, minimum, type arrays — is refused at registration with UNSUPPORTED_SCHEMA.
_CONSTRAINT_KEYS = {"type", "oneOf", "properties", "required", "additionalProperties", "items",
                    "enum", "const"}
_ANNOTATION_KEYS = {"description", "title", "examples"}


def dsh_schema(node: Any, defs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Rewrite a Pydantic JSON Schema into the subset dsh accepts.

    ``Optional[X]`` arrives as ``anyOf: [X, {type: null}]``; it becomes ``X``, and the key stays
    out of ``required`` — which is what makes it optional to dsh, and ``accept_null_defaults``
    already turns an explicit null back into the default if a model sends one anyway. ``$ref``
    is inlined. ``default`` is dropped rather than translated, because a null default under a
    single non-null type is itself an invalid schema there.
    """
    if not isinstance(node, dict):
        return {}
    defs = defs if defs is not None else dict(node.get("$defs") or node.get("definitions") or {})
    if "$ref" in node:
        target = defs.get(str(node["$ref"]).rsplit("/", 1)[-1], {})
        merged = {**target, **{k: v for k, v in node.items() if k != "$ref"}}
        return dsh_schema(merged, defs)
    for union in ("anyOf", "oneOf"):
        if union in node:
            options = [o for o in node[union] if not (isinstance(o, dict) and o.get("type") == "null")]
            base = {k: v for k, v in node.items() if k != union}
            if len(options) == 1:
                return dsh_schema({**options[0], **base}, defs)
            # A genuine multi-type union (rare in our tools): keep the first concrete option.
            # dsh's oneOf requires EXACTLY one match, which "a string or a number" does not
            # satisfy reliably, so a lossless translation is not available.
            if options:
                return dsh_schema({**options[0], **base}, defs)
    out: Dict[str, Any] = {}
    typ = node.get("type")
    if isinstance(typ, list):
        typ = next((t for t in typ if t != "null"), None)
    if typ:
        out["type"] = typ
    for key in _ANNOTATION_KEYS:
        if key in node and key != "title":
            out[key] = node[key]
    if "enum" in node:
        out["enum"] = [v for v in node["enum"] if v is not None]
    if "const" in node:
        out["const"] = node["const"]
    if "properties" in node:
        out["properties"] = {k: dsh_schema(v, defs) for k, v in node["properties"].items()}
        req = [k for k in node.get("required") or [] if k in out["properties"]]
        if req:
            out["required"] = req
    if "items" in node:
        out["items"] = dsh_schema(node["items"], defs)
    if "additionalProperties" in node and isinstance(node["additionalProperties"], bool):
        out["additionalProperties"] = node["additionalProperties"]
    return out


def analyze_tools(input_file_ids: Optional[List[str]], thread_key: Optional[str]) -> Dict[str, Any]:
    """The analyze peer's toolset, built the way ``default_analyze_fn`` builds it.

    Mirrors ``supervisor/graph.py`` factory by factory, including the attached-files gate:
    file, overlay, aggregate, temporal and spatial-statistics tools exist only when the
    conversation has files. Three things are deliberately left out, each because it belongs to
    the supervisor rather than to a tool: ``request_capability`` (there is no supervisor to
    fulfil it), the MCP spatial tools (a separate server process, not running here), and the
    unified-peer extras. A factory that fails is skipped, as the peer skips it.
    """
    from agent_runtime.executor_factory import child_thread_id
    from agent_runtime.supervisor.graph import (
        _MAP_DELIVERY_TOOLS,
        _VECTOR_FILE_TOOLS,
        _dedup_tools,
        _peer_kb_tools,
        _uploads_are_tabular_only,
    )

    files = list(input_file_ids or [])
    tools: List[Any] = []

    def add(build) -> None:
        try:
            tools.extend(build())
        except Exception:  # noqa: BLE001 - one optional toolset must not break the rest
            logger.exception("toolset failed to build; skipped")

    from agent_runtime.langchain_granular_tools import (
        make_langchain_geocode_tools,
        make_langchain_granular_tools,
        make_langchain_osm_tools,
        make_langchain_qgis_tools,
    )

    add(lambda: make_langchain_qgis_tools(session_id=child_thread_id(thread_key, "analysis_qgis")))
    kb = _peer_kb_tools()
    add(lambda: [t for t in make_langchain_granular_tools(enabled_search_methods=sorted(kb))
                 if getattr(t, "name", "") in kb])
    from extractors.geo_handles import make_geo_analysis_tools

    add(make_geo_analysis_tools)
    add(make_langchain_geocode_tools)
    add(make_langchain_osm_tools)
    from agent_runtime.admin_boundary_tools import make_admin_boundary_tools
    from agent_runtime.langchain_geo_tools import make_langchain_geo_tools

    add(make_admin_boundary_tools)
    if not files:
        add(lambda: [t for t in make_langchain_geo_tools(default_input_file_ids=None)
                     if str(getattr(t, "name", "")) in _MAP_DELIVERY_TOOLS])
        from agent_runtime.langchain_file_tools import make_conversation_file_tools

        add(make_conversation_file_tools)
    else:
        from agent_runtime.analysis_aggregate_tools import make_aggregate_tools
        from agent_runtime.analysis_overlay_tools import make_overlay_tools
        from agent_runtime.analysis_spatial_stats_tools import make_spatial_stats_tools
        from agent_runtime.analysis_temporal_tools import make_temporal_tools
        from agent_runtime.langchain_file_tools import make_langchain_file_tools

        add(make_langchain_file_tools)

        def geo():
            built = make_langchain_geo_tools(default_input_file_ids=files)
            if _uploads_are_tabular_only(files):
                built = [t for t in built if str(getattr(t, "name", "")) not in _VECTOR_FILE_TOOLS]
            return built

        add(geo)
        add(lambda: make_overlay_tools(default_input_file_ids=files))
        add(lambda: make_aggregate_tools(default_input_file_ids=files))
        add(lambda: make_temporal_tools(default_input_file_ids=files))
        add(lambda: make_spatial_stats_tools(default_input_file_ids=files))
    from agent_runtime.rs_embed_tools import make_rs_embed_tools, make_rs_embed_zonal_tools
    from agent_runtime.terrain_tools import make_terrain_tools

    add(lambda: make_rs_embed_tools(default_input_file_ids=files or None))
    add(lambda: make_terrain_tools(default_input_file_ids=files or None))
    add(lambda: make_rs_embed_zonal_tools(default_input_file_ids=files or None))
    from agent_runtime.code_execution import is_code_exec_enabled

    if is_code_exec_enabled():
        from agent_runtime.langchain_exec_tools import make_code_execution_tools

        add(lambda: make_code_execution_tools(default_input_file_ids=files or None,
                                              session_id=child_thread_id(thread_key, "codeexec")))
    from agent_runtime.capability_registry import flag_on

    if flag_on("AGENT_PUBLIC_FETCH"):
        from agent_runtime.public_data_tools import make_public_data_tools

        add(make_public_data_tools)
    if files:
        add(lambda: make_langchain_granular_tools(include_file_tools=False, session_id=thread_key))
    return {t.name: t for t in _dedup_tools(tools)}


def analyze_catalog_tools() -> Dict[str, Any]:
    """Every tool any conversation can be offered: the toolsets with and without files.

    dsh registers tools once, at boot, so the catalog is the union. A conversation with no files
    that calls a files-only tool is told so (``run_tool``), which is the one difference from the
    current peer, whose list changes per turn.
    """
    union = dict(analyze_tools(None, "catalog"))
    for name, tool in analyze_tools(["file_000000000000"], "catalog").items():
        union.setdefault(name, tool)
    return union


def build_tools() -> Dict[str, Any]:
    """The real tools, built by their own factories (no attached files in this proof)."""
    from agent_runtime.admin_boundary_tools import make_admin_boundary_tools
    from agent_runtime.langchain_geo_tools import make_langchain_geo_tools
    from agent_runtime.terrain_tools import make_terrain_tools

    tools = make_admin_boundary_tools() + make_terrain_tools() + make_langchain_geo_tools()
    by_name = {t.name: t for t in tools}
    missing = [n for n in EXPOSED if n not in by_name]
    if missing:
        raise RuntimeError(f"tool factories no longer provide {missing}")
    return {n: by_name[n] for n in EXPOSED}


def catalog(tools: Dict[str, Any]) -> List[Dict[str, Any]]:
    entries = []
    for name, tool in tools.items():
        schema = dsh_schema(tool.args_schema.model_json_schema())
        schema.pop("description", None)          # the tool description carries it once
        schema["type"] = "object"
        entries.append({"name": name, "description": tool.description or name,
                        "parameters": schema})
    return entries


# --------------------------------------------------------------------------- the registry


@dataclass
class Turn:
    query: str
    started: float = field(default_factory=time.time)
    calls: List[Dict[str, Any]] = field(default_factory=list)
    verify_retries: int = 0


@dataclass
class Session:
    user_id: Optional[str]
    role: Optional[int]
    thread_key: str               # what file_store.set_session sees; derived by the gateway
    chat_only: bool = False
    turn: Optional[Turn] = None
    input_file_ids: List[str] = field(default_factory=list)
    _tools: Optional[Dict[str, Any]] = None
    _tools_for: Tuple[str, ...] = ()

    def tools(self, toolset: str, fixed: Dict[str, Any]) -> Dict[str, Any]:
        """This conversation's tools: the fixed proof set, or the analyze set for its files."""
        if toolset != "analyze":
            return fixed
        key = tuple(self.input_file_ids)
        if self._tools is None or key != self._tools_for:
            self._tools, self._tools_for = analyze_tools(list(key), self.thread_key), key
        return self._tools


class Registry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: Dict[str, Session] = {}

    def register(self, sid: str, sess: Session) -> None:
        with self._lock:
            known = self._sessions.get(sid)
            if known is not None and (known.user_id, known.thread_key) != (sess.user_id, sess.thread_key):
                # A session id names ONE conversation of ONE user for its whole life; re-binding
                # it to someone else would hand them its history.
                raise PermissionError("session already bound to another conversation")
            self._sessions[sid] = known or sess

    def get(self, sid: str) -> Optional[Session]:
        with self._lock:
            return self._sessions.get(sid)


# --------------------------------------------------------------------------- tool calls


def run_tool(tools: Dict[str, Any], sess: Session, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Run one real tool as the session's user, in the session's conversation."""
    from agent_runtime import client_profile, file_store, identity
    from agent_runtime.map_layers import build_map_layers

    if name not in tools:
        record = {"name": name, "arguments": args, "ok": False, "map_layers": [], "seconds": 0.0,
                  "content": json.dumps({"ok": False, "error": f"{name} is not available in this "
                                         "conversation: it works on attached files, and none are "
                                         "attached", "available": sorted(tools)[:40]})}
        if sess.turn is not None:
            sess.turn.calls.append(record)
        return record

    def _call() -> Tuple[str, List[Dict[str, Any]]]:
        if sess.user_id:
            identity.set_user(identity.User(id=sess.user_id, role=int(sess.role or 0)))
        file_store.set_session(sess.thread_key)
        if sess.chat_only:
            client_profile.set_chat_only(True)
        out = tools[name].invoke(args)
        text = out if isinstance(out, str) else json.dumps(out, default=str)
        layers = [] if client_profile.chat_only() else build_map_layers(name, text)
        return text, layers

    # A fresh context per call: the ContextVars set above die with it, so no call leaks its
    # caller into the next one on this worker thread.
    started = time.time()
    try:
        text, layers = contextvars.Context().run(_call)
        ok = True
        try:
            parsed = json.loads(text)
            ok = not (isinstance(parsed, dict) and parsed.get("ok") is False)
        except ValueError:
            pass
    except Exception as exc:  # noqa: BLE001 - a tool failure goes back to the model as an error
        logger.exception("tool %s failed", name)
        text, layers, ok = json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}), [], False
    record = {"name": name, "arguments": args, "content": text, "ok": ok,
              "map_layers": layers, "seconds": round(time.time() - started, 2)}
    if sess.turn is not None:
        sess.turn.calls.append(record)
    return record


def save_upload(sess: Session, filename: str, data: bytes) -> Dict[str, Any]:
    """Store an upload in the session's conversation, as ``/agent/files/upload`` does."""
    import io

    from werkzeug.datastructures import FileStorage

    from agent_runtime import file_store, identity

    def _save() -> Dict[str, Any]:
        if sess.user_id:
            identity.set_user(identity.User(id=sess.user_id, role=int(sess.role or 0)))
        file_store.set_session(sess.thread_key)
        return file_store.save_uploaded_file(FileStorage(stream=io.BytesIO(data), filename=filename))

    record = contextvars.Context().run(_save)
    if record["file_id"] not in sess.input_file_ids:
        sess.input_file_ids.append(record["file_id"])
    return record


def verify(sess: Session, answer: str) -> Dict[str, Any]:
    """The supervisor's map check, on this turn's record. Returns a steer at most once a turn."""
    from agent_runtime.client_profile import chat_only  # noqa: F401 - see below
    from agent_runtime.supervisor.graph import (
        _CLAIMS_MAP_RE,
        _MAP_NOT_DELIVERED_OBSERVATION,
        _WANTS_MAP_RE,
        _map_delivered_this_turn,
    )

    turn = sess.turn
    if turn is None:
        return {"ok": True, "reason": "no open turn"}
    artifacts = {"tool_results": [{"name": c["name"], "content": c["content"]} for c in turn.calls]}
    on_map = _map_delivered_this_turn(artifacts)
    wants_map = bool(_WANTS_MAP_RE.search(turn.query or "") or _CLAIMS_MAP_RE.search(answer or ""))
    # The supervisor's retry is gated on attached files (`if input_file_ids and wants_map and not
    # on_map ...`): without them the analyse peer is not the one expected to draw. Dropping that
    # gate steered a follow-up whose answer mentioned an earlier turn's layer (measured, cmp1 #4).
    if sess.chat_only or not sess.input_file_ids or not wants_map or on_map:
        return {"ok": True, "wants_map": wants_map, "on_map": on_map}
    if turn.verify_retries >= 1:
        # Same budget as the supervisor: one corrective retry, then the answer ships as it is.
        return {"ok": False, "wants_map": True, "on_map": False, "exhausted": True}
    turn.verify_retries += 1
    return {"ok": False, "wants_map": True, "on_map": False, "steer": _MAP_NOT_DELIVERED_OBSERVATION}


# --------------------------------------------------------------------------- HTTP


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, tools, gateway_token: str, runtime_token: str,
                 toolset: str = "proof"):
        super().__init__(addr, Handler)
        # "proof": the fixed seven tools. "analyze": the analyze peer's toolset, built per
        # conversation for its attached files; `tools` is then the catalog union.
        self.toolset = toolset
        self.tools = tools
        self.catalog = catalog(tools)
        self.registry = Registry()
        self.gateway_token = gateway_token
        self.runtime_token = runtime_token


class Handler(BaseHTTPRequestHandler):
    server: Server

    def log_message(self, fmt, *args):  # noqa: D401 - quiet; the caller logs what matters
        logger.debug(fmt, *args)

    def _role(self) -> Optional[str]:
        got = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
        if got and hmac.compare_digest(got, self.server.gateway_token):
            return "gateway"
        if got and hmac.compare_digest(got, self.server.runtime_token):
            return "runtime"
        return None

    def _send(self, code: int, body: Any) -> None:
        data = json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> Dict[str, Any]:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def _session(self, sid: str) -> Optional[Session]:
        sess = self.server.registry.get(sid)
        if sess is None:
            # 404, not 403: the same answer as an id that was never minted (CLAUDE.md, Ownership).
            self._send(404, {"error": "unknown session"})
        return sess

    def do_GET(self) -> None:
        role = self._role()
        if role is None:
            return self._send(401, {"error": "unauthenticated"})
        parts = self.path.strip("/").split("/")
        if parts == ["tools"]:
            return self._send(200, {"tools": self.server.catalog})
        if len(parts) == 3 and parts[0] == "sessions" and parts[2] == "record" and role == "gateway":
            sess = self._session(parts[1])
            if sess is not None:
                turn = sess.turn
                self._send(200, {"calls": turn.calls if turn else [],
                                 "verify_retries": turn.verify_retries if turn else 0})
            return None
        return self._send(404, {"error": "no such route"})

    def do_POST(self) -> None:
        role = self._role()
        if role is None:
            return self._send(401, {"error": "unauthenticated"})
        parts = self.path.strip("/").split("/")
        body = self._body()
        if parts == ["sessions"]:
            if role != "gateway":
                return self._send(403, {"error": "only the gateway binds sessions"})
            try:
                self.server.registry.register(str(body["session_id"]), Session(
                    user_id=body.get("user_id"), role=body.get("role"),
                    thread_key=str(body["thread_key"]), chat_only=bool(body.get("chat_only"))))
            except PermissionError as exc:
                return self._send(409, {"error": str(exc)})
            return self._send(200, {"ok": True})
        if len(parts) == 3 and parts[0] == "sessions":
            sess = self._session(parts[1])
            if sess is None:
                return None
            if parts[2] == "turn":
                if role != "gateway":
                    return self._send(403, {"error": "only the gateway opens turns"})
                sess.turn = Turn(query=str(body.get("query") or ""))
                return self._send(200, {"ok": True})
            if parts[2] == "verify":
                return self._send(200, verify(sess, str(body.get("answer") or "")))
            if parts[2] == "files":
                if role != "gateway":
                    return self._send(403, {"error": "only the gateway uploads"})
                import base64

                rec = save_upload(sess, str(body.get("filename") or "upload.bin"),
                                  base64.b64decode(body.get("data_b64") or b""))
                return self._send(200, {"file": rec, "input_file_ids": sess.input_file_ids})
        if len(parts) == 2 and parts[0] == "call":
            name = parts[1]
            if name not in self.server.tools:
                return self._send(404, {"error": f"unknown tool {name!r}",
                                        "tools": list(self.server.tools)})
            sess = self._session(str(body.get("session_id") or ""))
            if sess is None:
                return None
            args = body.get("arguments") if isinstance(body.get("arguments"), dict) else {}
            return self._send(200, run_tool(sess.tools(self.server.toolset, self.server.tools),
                                            sess, name, args))
        return self._send(404, {"error": "no such route"})


def serve(port: int, gateway_token: str, runtime_token: str, toolset: str = "proof") -> Server:
    tools = analyze_catalog_tools() if toolset == "analyze" else build_tools()
    srv = Server(("127.0.0.1", port), tools, gateway_token, runtime_token, toolset=toolset)
    threading.Thread(target=srv.serve_forever, daemon=True, name="dsh-tool-server").start()
    return srv


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--port", type=int, default=18500)
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO)
    gw, rt = os.environ["DSH_PROOF_GATEWAY_TOKEN"], os.environ["DSH_PROOF_RUNTIME_TOKEN"]
    srv = Server(("127.0.0.1", a.port), build_tools(), gw, rt)
    logger.info("tool server on 127.0.0.1:%d with %d tools", a.port, len(srv.tools))
    srv.serve_forever()


if __name__ == "__main__":
    main()
