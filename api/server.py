import io
import os
import logging
import json
from contextlib import nullcontext
from functools import wraps
from pathlib import Path
from typing import Any, Optional
from uuid import uuid4

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, request, send_file, stream_with_context
from flask_cors import CORS
from flasgger import NO_SANITIZER, Swagger

from rag_pipeline.agent_file_store import (StoreFull, delete_conversation_files, may_read as file_store_may_read,
                                           require_file_record, require_room,
                                           reset_session as reset_file_store_session,
                                           resolve_file_id, save_uploaded_file,
                                           set_session as set_file_store_session, upload_bytes)
from rag_pipeline.agent_chat_service import run_agent_chat, stream_agent_chat_events
from agent_runtime import access, deployment_mode, identity, platform_endpoints
from agent_runtime.strict_json import strict_dumps, strict_json_bytes
from agent_runtime.client_profile import (requested_validation, reset_chat_only, reset_validation,
                                          set_chat_only, set_validation)
from agent_runtime import create_mode, single_loop, turn_control
from agent_runtime.plugins import profile as deployment_profile
from api import internal_routes as _internal_routes  # gateway G3a; inert unless AGENT_GATEWAY_TOKEN is set
# Gateway G3e: who the caller is, and what a chat request means, live in the gateway
# (gateway/signin.py, gateway/request_contract.py) and are imported back, so the routes below
# read as they did. A new sign-in or request rule goes there, not here.
from gateway import pause, turn_jobs
from gateway.request_contract import (DEMO_MODEL_DEFAULT, DEMO_PROVIDER_DEFAULT,  # noqa: F401
                                      PERSISTENT_MEMORY_ENV, _assert_chat_memory_owner,
                                      _client_may_choose_the_model, _coalesce, _cors_origins, cors_allowed_origins,
                                      _daily_limit_refusal, _demo_mode, _demo_model,
                                      _chat_request_body, _normalize_agent_chat_request,
                                      _parse_enabled_search_methods, _parse_mcp_modules,
                                      _persistent_memory_allowed, _sse_event, limit_bodies, upload_max_mb)
from gateway.signin import (_extract_presented_api_key, _extract_user_token,  # noqa: F401
                            _get_agent_chat_api_key, _identity_error_response, _identity_reason,
                            _request_chat_only, _require_agent_chat_api_key, _require_user,
                            _service_key_presented, _token_strict)
from rag_pipeline.memory_module import (ConversationDeleted, MemoryAccessDenied,
                                        PersistentMemoryDisabled, SnapshotTooLarge,
                                        assert_owner as assert_memory_owner,
                                        delete_conversation, get_session_snapshot, get_turn_trace,
                                        list_memories, list_turn_traces, save_session_snapshot)
from rag_pipeline.pipeline import run_pipeline

app = Flask(__name__)
limit_bodies(app)

# Load environment variables, then what the deployment's profile decides (stage 365)
load_dotenv()
access.check_mode(deployment_profile.apply())

# Configure logging (before _cors_origins, which warns)
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# supports_credentials: the platform's pages call the agent with `credentials: 'include'` (their
# session cookie), and a browser refuses the answer unless it carries
# Access-Control-Allow-Credentials: true (dev.i-guide.io against the prototype server, 2026-12-03).
# Safe only with an explicit list, which _cors_origins guarantees: it drops a "*". The platform's
# own sites (https://*.i-guide.io) are always on it, by an anchored pattern (cors_allowed_origins),
# so their pages may send their JWT (cookie or Authorization) and X-API-KEY.
CORS(app, origins=cors_allowed_origins(), supports_credentials=True)

# The page at /apidocs/. A route describes itself in its docstring, as Markdown; without NO_SANITIZER flasgger
# makes <br/> of the line breaks, and lists and paragraphs come apart. test_apidocs_spec.py holds what is said
# of the chat routes to what they do.
swagger = Swagger(app, sanitizer=NO_SANITIZER, template={
    "tags": [{"name": "Agent Chat"}, {"name": "Agent Files"}],          # these first, then the others
    "info": {"title": "I-GUIDE agent", "version": "1", "description": """
An agent that answers questions with the I-GUIDE catalogue, the web, and its own analysis of geospatial data. Most
clients need only `POST /agent/chat/stream` and the routes for files.

**Who may call.** Where people sign in with I-GUIDE, send their access token, as the platform's cookie or as
`Authorization: Bearer <token>`. A program that calls for itself sends this deployment's key as `X-API-KEY`, where there
is one. A caller who is refused gets a 401 or a 403 with a `reason`, for instance `token_expired`: get a new token and
ask again. `GET /agent/whoami` says who the server takes a caller for.

**What is not here.** The routes for tools and skills, rules, moderation, the compute environment and admin mode serve
this project's own page and may change with it.
"""}})


# ---------------------------------------------------------------------------
# API key auth
# ---------------------------------------------------------------------------


# At import, so it appears once in the container log rather than per request. An open
# deployment should never be a thing someone discovers from its behaviour, and the mode an
# operator THINKS is set is the one thing worth stating out loud on every boot.
logger.info("Agent deployment mode: %s (api key %s, platform tier %s)",
            deployment_mode.current_mode(),
            "configured" if _get_agent_chat_api_key() else "NOT configured",
            platform_endpoints.current_tier() or "unset")
if platform_endpoints.consistency_warning():
    logger.warning("%s", platform_endpoints.consistency_warning())
# Said at boot for the same reason as the tier/cookie mismatch above: an agent quietly talking
# to a cluster the rest of the tier has moved off is not a state anyone goes looking for.
if platform_endpoints.opensearch_drift_warning():
    logger.warning("%s", platform_endpoints.opensearch_drift_warning())
# Names only, never values — the same rule /agent/whoami follows for cookies.
if platform_endpoints.opensearch_credential_warning():
    logger.warning("%s", platform_endpoints.opensearch_credential_warning())
# Supported and deliberate, but not a thing to discover from surprising search results.
if platform_endpoints.search_tier_note():
    logger.info("%s", platform_endpoints.search_tier_note())
if deployment_mode.boot_warning():
    logger.warning("%s", deployment_mode.boot_warning())
# The plugin registry is built here, at import, so a profile that names no plugin stops the boot
# instead of reading as a feature that went missing (stage 107). Let it raise.
from agent_runtime import plugins as _plugins  # noqa: E402

_profile = _plugins.registry().profile
logger.info("Profile: %s", f"{_profile.name} ({', '.join(_profile.paths)})" if _profile.name
            else "none (AGENT_PROFILE unset: every plugin, nothing configured)")
logger.info("Who may, by role: %s. An admin can name others (stage 365).",
            ", ".join(f"{right} {who}" for right, who in access.roles().items()))
if _profile.settings:
    logger.info("Settings from the profile: %s", ", ".join(f"{k}={v}" for k, v in _profile.settings.items()))
logger.info("Plugins loaded: %s", ", ".join(p.id for p in _plugins.registry().plugins()))
if _plugins.registry().left_out:
    logger.info("Plugins left out: %s", ", ".join(sorted(_plugins.registry().left_out)))
# A rules file the deployment names must be valid: rules meant to apply must not silently apply
# nothing (agent_runtime/rules.py, stage 119). A bad file stops the boot, as a bad manifest does.
from agent_runtime import rules as _rules  # noqa: E402

logger.info("Rules from %s: %d", _rules.FILE_ENV, len(_rules.deployment_rules()))
# The shared dev profile (stage 126), said at boot: its absence when expected, or its presence on a
# deployment that should identify people, is a setting to notice before the first turn.
if identity.dev_stand_in() is not None:
    logger.warning("Shared dev profile %r owns skills, tools, rules and switches for callers who "
                   "are not signed in (%s)", identity.dev_stand_in().id, identity.DEV_USER_ENV)
# Local mode names every endpoint it can still reach, local or REMOTE. The writes this mode
# exists to prevent were silent: nothing said "this laptop is about to write to production".
for _line in deployment_mode.local_mode_report():
    logger.warning("%s", _line)


def require_api_key(view):
    """Gate a route on the same credentials /agent/chat accepts.

    The decorator is backend_swap's (M0): /query and /query/batch had no check of any kind, so
    the RAG pipeline answered anonymous callers even in token mode. The CHECK is prototype's —
    `_require_user()` then `_require_agent_chat_api_key(user)` — so these routes and the agent
    routes cannot disagree about who may call them: a verified platform user, the service key,
    or demo mode. That includes prototype's documented choice that an unset service key leaves
    the key check open outside token mode; tightening that is a separate decision.
    """
    @wraps(view)
    def wrapper(*args, **kwargs):
        try:
            user = _require_user()
        except identity.IdentityError as exc:
            return _identity_error_response(exc)
        try:
            _require_agent_chat_api_key(user)
        except PermissionError as exc:
            return jsonify({"error": str(exc)}), 403
        return view(*args, **kwargs)

    return wrapper


# ---------------------------------------------------------------------------
# Request / response normalization
# ---------------------------------------------------------------------------


def _keep_platform_elements(formatted: dict) -> None:
    """Narrow a chat-only result's `elements` and `agent_result.orchestration_result.evidence` to
    the platform's own element types. Copies on the way down: the payload is also what the turn's
    trace and history were built from."""
    from agent_runtime.client_profile import platform_elements_only

    if isinstance(formatted.get("elements"), list):
        formatted["elements"] = platform_elements_only(formatted["elements"])
        formatted["count"] = len(formatted["elements"])
    agent_result = formatted.get("agent_result")
    orch = agent_result.get("orchestration_result") if isinstance(agent_result, dict) else None
    if isinstance(orch, dict) and isinstance(orch.get("evidence"), list):
        formatted["agent_result"] = {**agent_result, "orchestration_result": {
            **orch, "evidence": platform_elements_only(orch["evidence"])}}


def _format_agent_chat_result(payload: dict) -> dict:
    """Align output shape to the legacy Node /llm/search result object."""
    answer = payload.get("answer") or ""
    elements = payload.get("elements") or []
    retrieval_steps = payload.get("retrievalSteps") or payload.get("retrieval_steps") or []
    react_history = payload.get("reactHistory") or payload.get("react_history") or []

    formatted = {
        "answer": answer,
        "message_id": payload.get("message_id"),
        "elements": elements,
        "count": int(payload.get("count") or (len(elements) if isinstance(elements, list) else 0)),
        "retrievalSteps": retrieval_steps,
        "reactHistory": react_history,
        "memoryId": payload.get("memoryId") or payload.get("memory_id"),
        "threadId": payload.get("threadId") or payload.get("thread_id"),
        "routeTrace": payload.get("routeTrace") or payload.get("route_trace") or {},
        "artifacts": payload.get("artifacts") or {},
        "agent_result": payload.get("agent_result") or {},
        "fileIds": payload.get("fileIds") or payload.get("file_ids") or [],
        "skillPaths": payload.get("skillPaths") or payload.get("skill_roots") or [],
        "availableSkills": payload.get("availableSkills") or payload.get("available_skills") or [],
        "opengeodata_results": payload.get("opengeodata_results") or [],
    }
    from agent_runtime.client_profile import chat_only

    if chat_only():
        # Says which profile answered, so a caller can tell a chat-only turn from a map one.
        formatted["chatOnly"] = True
        # The platform draws every evidence document as one of its knowledge elements; anything
        # else (web pages, OpenGeoData records) became an "undefined" card with no thumbnail.
        # OpenGeoData is already in `opengeodata_results`, extracted before this.
        _keep_platform_elements(formatted)
    from agent_runtime.client_profile import validation_enabled

    if not validation_enabled():
        # An answer no model audited says so, wherever the caller reads it.
        formatted["validation"] = False
    usage = payload.get("usage")
    if usage:
        # What the turn's model calls cost: per call, per model and in total. cost_usd is None
        # for a model with no per-token price (Lumen), never 0 (agent_runtime/model_pricing.py).
        formatted["usage"] = usage
    warning = payload.get("warning")
    if warning:
        formatted["warning"] = warning
    return formatted


def _humanize_stage(value: str) -> str:
    text = str(value or "").strip().replace("_", " ")
    return text[:1].upper() + text[1:] if text else "Status"


def _category_for_agent_role(role: object) -> str:
    role_text = str(role or "").strip().lower()
    if role_text in {"search", "search_agent"} or "search" in role_text:
        return "search"
    if role_text in {"analysis", "analysis_agent", "code", "code_agent", "verification"}:
        return "analysis"
    return "analysis"


# 900 chars cut a python traceback off before its last frame — the one naming the error — so the
# expandable trace row had nothing useful to expand into. 4000 is enough for a stack trace and a
# tool's argument dict while still being a bound: the trace is a stream, not a transport for
# results, and a 15 MB GeoJSON must never travel down it.
_TRACE_TEXT_LIMIT = int(os.getenv("AGENT_TRACE_SSE_TEXT_LIMIT") or 4000)


def _short_text(value: object, limit: int = _TRACE_TEXT_LIMIT) -> str:
    text = value if isinstance(value, str) else str(value or "")
    text = " ".join(text.split())
    return text if len(text) <= limit else f"{text[:limit]}..."


def _agent_trace_event(payload: dict) -> dict:
    """Convert low-level LLM/tool payloads into browser-friendly trace events."""
    kind = str(payload.get("kind") or payload.get("type") or "").strip()
    if kind == "llm_tool_decision":
        calls = payload.get("tool_calls") or []
        if not calls and payload.get("name"):
            calls = [{"name": payload.get("name"), "args": payload.get("args") or {}}]
        return {
            "type": "tool_call",
            "agent": payload.get("agent") or "",
            "label": "LLM tool decision",
            "message": "; ".join(
                f"{call.get('name', 'unknown_tool')}({json.dumps(call.get('args') or {}, ensure_ascii=True, default=str)})"
                for call in calls
                if isinstance(call, dict)
            ),
            "tool_calls": calls,
            "detail": payload,
        }
    if kind == "tool_result":
        tool_name = payload.get("tool_name") or payload.get("name") or ""
        content = payload.get("content")
        parsed = payload.get("parsed")
        return {
            "type": "tool_result",
            "agent": payload.get("agent") or "",
            "label": f"Tool result {tool_name}".strip(),
            "message": _short_text(parsed if parsed is not None else content),
            "tool_name": tool_name,
            "detail": payload,
        }
    if kind == "llm_message":
        return {
            "type": "llm_message",
            "agent": payload.get("agent") or "",
            "label": "LLM message",
            "message": _short_text(payload.get("content") or ""),
            "detail": payload,
        }
    if kind == "llm_start":
        return {
            "type": "llm_start",
            "agent": payload.get("agent") or "",
            "label": payload.get("label") or "LLM request",
            "message": _short_text(payload.get("message") or "LLM request started"),
            "detail": payload,
        }
    if kind == "llm_error":
        return {
            "type": "llm_error",
            "agent": payload.get("agent") or "",
            "label": payload.get("label") or "LLM error",
            "message": _short_text(payload.get("message") or payload),
            "detail": payload,
        }
    if kind in {"mcp_call_start", "mcp_call_end", "mcp_call_error"}:
        tool_name = payload.get("tool_name") or payload.get("mcp_tool_name") or "mcp tool"
        labels = {
            "mcp_call_start": "MCP call started",
            "mcp_call_end": "MCP call completed",
            "mcp_call_error": "MCP call failed",
        }
        return {
            "type": kind,
            "agent": payload.get("agent") or "",
            "label": payload.get("label") or labels[kind],
            "message": _short_text(payload.get("message") or tool_name),
            "tool_name": tool_name,
            "detail": payload,
        }
    if kind == "tool_error":
        tool_name = payload.get("tool_name") or payload.get("name") or ""
        return {
            "type": "tool_error",
            "agent": payload.get("agent") or "",
            "label": f"Tool error {tool_name}".strip(),
            "message": _short_text(payload.get("message") or payload),
            "tool_name": tool_name,
            "detail": payload,
        }
    if kind == "agent_route_decision":
        route_trace = payload.get("route_trace") or {}
        route = route_trace.get("route") or payload.get("route") or "unknown"
        intent = route_trace.get("intent") or payload.get("intent") or "unknown"
        allowed = payload.get("allowed_tools") or route_trace.get("allowed_tools") or []
        extra = f"; tools={', '.join(map(str, allowed[:6]))}" if isinstance(allowed, list) and allowed else ""
        return {
            "type": "route_decision",
            "agent": payload.get("agent") or "",
            "label": "Route decision",
            "message": f"route={route}; intent={intent}{extra}",
            "detail": payload,
        }
    return {
        "type": kind or "message",
        "agent": payload.get("agent") or "",
        "label": kind or "Trace",
        "message": _short_text(payload.get("content") or payload.get("message") or payload),
        "detail": payload,
    }


def _diagnostic_agent_trace_events(diagnostics: object) -> list[dict]:
    """Expand recursion diagnostics into readable SSE trace events."""
    if not isinstance(diagnostics, dict):
        return []
    events: list[dict] = []
    call_counts = diagnostics.get("tool_call_counts")
    if isinstance(call_counts, dict) and call_counts:
        events.append(
            {
                "type": "diagnostic_summary",
                "agent": "agent",
                "label": "Recursion diagnostic",
                "message": "Tool calls observed: "
                + ", ".join(f"{name} x{count}" for name, count in sorted(call_counts.items())),
                "detail": {
                    "thread_id": diagnostics.get("thread_id"),
                    "recursion_limit": diagnostics.get("recursion_limit"),
                    "tool_call_counts": call_counts,
                },
            }
        )

    for idx, item in enumerate(diagnostics.get("recent_messages") or [], start=1):
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").lower()
        content = _short_text(item.get("content") or "")
        tool_calls = item.get("tool_calls")
        name = str(item.get("name") or "").strip()
        if role in {"human", "humanmessage", "user"}:
            events.append(
                {
                    "type": "user_message",
                    "agent": "",
                    "label": "User",
                    "message": content,
                    "sequence": idx,
                    "detail": item,
                }
            )
        elif isinstance(tool_calls, list) and tool_calls:
            events.append(
                {
                    "type": "tool_call",
                    "agent": "llm",
                    "label": "LLM tool decision",
                    "message": "; ".join(
                        f"{call.get('name', 'unknown_tool')}({json.dumps(call.get('args') or {}, ensure_ascii=True, default=str)})"
                        for call in tool_calls
                        if isinstance(call, dict)
                    ),
                    "sequence": idx,
                    "tool_calls": tool_calls,
                    "detail": item,
                }
            )
        elif role in {"tool", "toolmessage"} or name:
            events.append(
                {
                    "type": "tool_result",
                    "agent": "tool",
                    "label": f"Tool result {name}".strip(),
                    "message": content,
                    "sequence": idx,
                    "tool_name": name,
                    "detail": item,
                }
            )
        elif role in {"ai", "aimessage", "assistant"}:
            events.append(
                {
                    "type": "llm_message",
                    "agent": "llm",
                    "label": "LLM message",
                    "message": content or "(empty message)",
                    "sequence": idx,
                    "detail": item,
                }
            )
    return events


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _format_elements(retrieved_documents):
    """Convert internal evidence entries into the simplified element payload expected by the UI."""
    elements = []
    opengeodata_count = 0
    for entry in retrieved_documents:
        document = (entry or {}).get("document") or {}
        metadata = (entry or {}).get("metadata") or {}
        source = entry.get("source", "unknown")
        resource_type = document.get("resource-type") or document.get("element_type")

        if source == "opengeodata" or resource_type == "opengeodata":
            opengeodata_count += 1

        elements.append(
            {
                "_id": document.get("doc_id") or metadata.get("hit_id"),
                "_score": entry.get("score"),
                "contributor": document.get("contributor"),
                "contents": document.get("contents"),
                "resource-type": resource_type,
                "title": document.get("title"),
                "authors": document.get("authors") or [],
                "tags": document.get("tags") or [],
                "thumbnail-image": document.get("thumbnail-image") or document.get("thumbnail_image"),
                "source": source,
            }
        )
    if opengeodata_count > 0:
        logger.info(f"Formatted {opengeodata_count} opengeodata results in {len(elements)} total elements")
    return elements


def _pipeline_params(data):
    return data.get('params', {
        "top_k": 8,
        "max_context_tokens": 6000,
        "enable_llm_reranker": True
    })


def _pipeline_response(result):
    evidence = result.get("evidence", {}) or {}
    retrieved_documents = evidence.get("retrieved_documents", []) or []
    elements = _format_elements(retrieved_documents)
    trace = result.get("trace_observability", {}) or {}
    planner = result.get("planner_reasoning", {}) or {}

    return {
        "answer": (
            (result.get("answer") or {}).get("final_composed_answer")
            or "No answer"
        ),
        "message_id": str(uuid4()),
        "elements": elements,
        "count": len(elements),
        "retrievalSteps": trace.get("retrieval_routing_decisions") or [],
        "reactHistory": planner.get("react_history") or trace.get("react_history") or [],
    }


# --------------------------------------------------------------------------- #
# Turning an exception into something a user can act on
# --------------------------------------------------------------------------- #

def _classify_stream_error(exc: BaseException) -> dict:
    """A stable user-facing message plus a machine-readable class, from a raw exception.

    The stream used to emit ``{"error": str(e)}`` verbatim, so a user could be shown
    ``claude CLI was killed by signal 11 (model=sonnet) with no diagnostic output after 3
    attempt(s)`` — accurate, and useless to them. It names an internal tool, gives no action,
    and reads like a crash report because it is one.

    The raw text is kept under ``detail`` rather than dropped: whoever is debugging still needs
    it, and the prototype renders it below the message.
    """
    text = f"{type(exc).__name__}: {exc}"
    low = str(exc).lower()

    if type(exc).__name__ == "TooManyTurns":            # agent_runtime/turn_control.py
        return {"code": "busy", "retryable": True, "error": str(exc)}
    if type(exc).__name__ == "ClaudeCliUnavailable" or "re-authenticate" in low or (
            "401" in low and "auth" in low):
        return {"code": "llm_unauthenticated", "retryable": False,
                "error": "The language-model backend is not authenticated, so this request "
                         "could not be answered. This needs an operator to restore "
                         "credentials — retrying will not help.",
                "detail": text}
    if any(m in low for m in ("killed by signal", "timed out", "429", "529",
                             "transient", "overloaded", "503", "502")):
        return {"code": "llm_transient", "retryable": True,
                "error": "The language-model backend failed partway through this request. "
                         "This is usually temporary — please try again.",
                "detail": text}
    if "connection" in low or "unreachable" in low or "refused" in low:
        return {"code": "backend_unreachable", "retryable": True,
                "error": "A backend service could not be reached while answering this "
                         "request. Please try again shortly.",
                "detail": text}
    return {"code": "internal_error", "retryable": True,
            "error": "Something went wrong while answering this request. Please try again; "
                     "if it keeps happening, report the detail below.",
            "detail": text}


def _normalize_uploaded_files():
    files = []
    files.extend(request.files.getlist("files"))
    single = request.files.get("file")
    if single is not None:
        files.append(single)
    return [item for item in files if getattr(item, "filename", None)]


def _upload_thread_id() -> Optional[str]:
    """The conversation an upload belongs to: `threadId`/`thread_id` in the form, else the query.

    The same field under the same two spellings that the chat routes bind around a turn, and
    normalised the same way, so an upload and the turns that use it carry one id. The form wins
    because it is what the client composed for this upload. None when the client sent none.
    """
    value = _coalesce(request.form.get("threadId"), request.form.get("thread_id"),
                      request.args.get("threadId"), request.args.get("thread_id"))
    return str(value).strip() if value is not None else None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.route('/health', methods=['GET'])
def health():
    """
    Health check endpoint.

    ---
    tags:
      - Health
    produces:
      - application/json
    responses:
      200:
        description: Service is healthy.
        schema:
          type: object
          properties:
            status:
              type: string
              example: healthy
            service:
              type: string
              example: rag-pipeline
            turns:
              type: object
              description: How many turns work now, and how many wait for a place. A restart cuts them.
    """
    turns = turn_control.places()
    # A turn that has done its work still has its answer to save and to send.
    turns["working"] = max(turns["working"], pause.under_way() - turns["waiting"])
    return jsonify({"status": "healthy", "service": "rag-pipeline", "turns": turns}), 200


# Read relative to the repository root, which is /app in the agent-api image, so the page is a
# deployment input: rag_pipeline/Dockerfile copies it there, and
# rag_pipeline/tests/test_image_dashboard_page.py fails if that COPY is dropped or misplaced.
_DASHBOARD_PAGE = Path(__file__).resolve().parent.parent / "examples" / "agent_chat_stream_demo.html"


@app.route('/agent/dashboard', methods=['GET'])
def agent_dashboard():
    """Serve the local streaming agent dashboard."""
    return send_file(_DASHBOARD_PAGE)


@app.route('/agent/ui-config', methods=['GET'])
def agent_ui_config():
    """What the browser needs to know before it can render its own chrome.

    Deliberately UNAUTHENTICATED and deliberately tiny: a client that cannot yet authenticate is
    exactly the client that needs to ask whether it has to. It answers only whether this
    deployment is in demo mode and whether a key is required — never the key itself, and nothing
    else about the configuration.
    """
    demo = _demo_mode()
    body = {
        # `mode` is the field to read. `demo_mode` stays for clients built before modes existed:
        # dropping it would blank the settings panel on every page still holding an old bundle.
        "mode": deployment_mode.current_mode(),
        "demo_mode": demo,
        "api_key_required": bool(_get_agent_chat_api_key()) and not demo,
        # False in local mode. Additive: a client that ignores it is unaffected, and one that
        # reads it can stop offering to save what the server will not keep.
        "persistent_memory": deployment_mode.persistent_memory_allowed(),
        # What the page checks before it sends files (0: no limit), so that nobody waits for a refusal.
        "max_upload_mb": upload_max_mb(),
    }
    if deployment_mode.is_token():
        # Where the CLIENT refreshes an expired token. The agent never handles refresh tokens:
        # the browser calls the platform directly, which re-mints the .i-guide.io cookie. Sent
        # from here rather than compiled into the bundle so the same build runs against any
        # tier — the dev and production backends are different hosts.
        body["refresh_url"] = platform_endpoints.refresh_url()
        body["signin_url"] = platform_endpoints.signin_url()
    return jsonify(body)


@app.route('/agent/whoami', methods=['GET'])
def agent_whoami():
    """
    Who the server thinks you are, and — when it thinks nobody — why.
    ---
    tags:
      - agent
    produces:
      - application/json
    responses:
      200:
        description: >-
          `{ mode, verify, signedIn, user: {id, role, roleName?}|null, permitted, reason,
          cookiesSeen, expectedCookie, platformTier, checkTokensUrl, signinUrl, requiredRole,
          requiredRoleName, askedForAccess? }`. Always 200, even when the caller is anonymous or refused: this
          endpoint exists to EXPLAIN a refusal, so answering with one would defeat it.
          Everything the profile renders comes from here, including where to sign in.
    """
    body = {
        "mode": deployment_mode.current_mode(),
        "signedIn": False,
        "user": None,
        "permitted": False,
        "reason": None,
        # Names only, never values. A cookie value is a live credential; the NAME is what is
        # actually in question when a tier turns out to use a different one than configured,
        # and no amount of guessing beats the server saying what arrived.
        "cookiesSeen": sorted(request.cookies.keys()),
        "expectedCookie": identity.cookie_name(),
        # Machine-readable twin of `reason`. Clients act on this; `reason` is for a human
        # reading a log or a support request.
        "reasonCode": None,
    }
    # Every field below reads configuration that REFUSES TO GUESS: an unrecognised
    # PLATFORM_TIER raises rather than picking a platform, and an unparseable AGENT_MIN_ROLE
    # raises rather than widening access. Both are right — and both would turn this endpoint
    # into a 500 in precisely the situation it exists to explain. So each is reported when it
    # can be read, left null when it cannot, and the misconfiguration itself becomes the
    # `reason`, which is the one place a human is going to look.
    #
    # `signinUrl` is here, and not only on /agent/ui-config, because the profile renders from
    # this response alone: the state that most needs a sign-in link is the signed-out one,
    # where whoami already knows everything else.
    for key, read in (
        ("platformTier", platform_endpoints.current_tier),
        ("checkTokensUrl", platform_endpoints.check_tokens_url),
        ("signinUrl", platform_endpoints.signin_url),
        ("requiredRole", identity.min_role),
    ):
        try:
            body[key] = read()
        except (identity.IdentityError, ValueError) as exc:
            body[key] = None
            body["reason"] = f"{type(exc).__name__}: {exc}"
    body["requiredRoleName"] = identity.role_name(body.get("requiredRole"))

    try:
        body["verify"] = identity.verify_mode()
    except identity.IdentityError as exc:
        body["verify"] = None
        body["reason"], body["reasonCode"] = str(exc), _identity_reason(exc)
        return jsonify(body)

    if not deployment_mode.is_token():
        body["reason"] = "this deployment does not identify callers"
        body["reasonCode"] = "no_identity_in_this_mode"
        return jsonify(body)

    token = _extract_user_token()
    if not token:
        body["reason"] = "no access token was presented"
        body["reasonCode"] = "not_signed_in"
        return jsonify(body)
    try:
        user = identity.identify(token)
    except identity.IdentityError as exc:
        # `token_expired` here is the one a client must ACT on rather than display: the access
        # cookie aged out, the refresh cookie almost certainly has not, and telling someone to
        # sign in again when one silent refresh would do it is the worst of the options.
        body["reason"], body["reasonCode"] = f"{type(exc).__name__}: {exc}", _identity_reason(exc)
        return jsonify(body)

    body["signedIn"] = True
    body["user"] = user.to_dict()
    try:
        identity.authorize(user)
        body["permitted"] = True
    except identity.InsufficientRole as exc:
        body["reason"], body["reasonCode"] = str(exc), _identity_reason(exc)
        body["askedForAccess"] = bool(access.asked(user.id))
    return jsonify(body)


def _signed_in():
    """``(user, None)`` for whoever the platform says is calling, whether or not they may use the agent."""
    if not deployment_mode.is_token():
        return None, (jsonify({"error": "This deployment does not identify callers.",
                               "reason": "no_identity_in_this_mode"}), 403)
    try:
        return identity.identify(_extract_user_token()), None
    except identity.IdentityError as exc:
        return None, _identity_error_response(exc)


@app.route('/agent/conversations', methods=['GET'])
def agent_conversations():
    """
    The signed-in user's own conversations, newest first.
    ---
    tags:
      - agent
    produces:
      - application/json
    responses:
      200:
        description: >-
          `{ "conversations": [ { memoryId, conversationName, createdAt, updatedAt } ] }`.
          Summaries only, never transcripts. Outside token mode this is always empty: a
          deployment that identifies nobody has no "your" conversations to list.
      401:
        description: The access token expired. Refresh it and retry.
      403:
        description: Not signed in, or this account is not permitted to use the agent.
    """
    try:
        try:
            user = _require_user()
        except identity.IdentityError as exc:
            return _identity_error_response(exc)
        if not user:
            # Deliberately 200-with-nothing rather than an error: dev and demo have no users,
            # and a client that shows a history pane should render it empty, not break.
            return jsonify({"conversations": []})
        token = identity.set_user(user)
        try:
            return jsonify({"conversations": list_memories(limit=50)})
        finally:
            identity.reset_user(token)
    except Exception as exc:  # noqa: BLE001
        logger.error("Error listing conversations: %s", exc, exc_info=True)
        return jsonify({"error": f"Internal server error: {exc}"}), 500


@app.route('/agent/conversations/<memory_id>', methods=['GET', 'PUT'])
def agent_conversation(memory_id):
    """
    Read or write the client's view of one conversation.
    ---
    tags:
      - agent
    produces:
      - application/json
    parameters:
      - in: path
        name: memory_id
        type: string
        required: true
      - in: body
        name: body
        required: false
        description: >-
          On PUT, the client's own conversation record — the `StoredSession` shape from
          `map-ui-prototype/src/sessionStore.ts`: messages, layer DESCRIPTORS (a sourceUrl to
          re-fetch, or small inline geometry), every fileId used across the session, region,
          model and provider. `owner_id`, `chat_history` and the timestamps are server-owned and
          ignored if sent.
        schema:
          type: object
    responses:
      200:
        description: The stored record (GET), or what was written (PUT).
      401:
        description: The access token expired. Refresh it and retry.
      403:
        description: Not signed in, or not permitted.
      404:
        description: No such conversation, or it belongs to someone else.
      413:
        description: The record is larger than this store will hold.
    """
    try:
        try:
            user = _require_user()
        except identity.IdentityError as exc:
            return _identity_error_response(exc)
        if not deployment_mode.persistent_memory_allowed():
            # BEFORE assert_memory_owner, which reads the store. A PUT is accepted and declined
            # in the body rather than failed: the client keeps its own copy, and a store that is
            # deliberately off is not an error for it to report.
            if request.method == 'PUT':
                return jsonify({"stored": False, "reason": "persistent_memory_disabled"})
            return jsonify({"error": "Conversations are not stored in local mode.",
                            "reason": "persistent_memory_disabled"}), 404
        token = identity.set_user(user)
        try:
            try:
                assert_memory_owner(memory_id)
            except MemoryAccessDenied:
                # Same 404-not-403 rule as everywhere else: a 403 confirms the id exists.
                logger.info("Conversation refused: %s is not this caller's", memory_id)
                return jsonify({"error": "No conversation found for that id.",
                                "reason": "not_your_conversation"}), 404

            if request.method == 'GET':
                snapshot = get_session_snapshot(memory_id)
                if snapshot is None:
                    return jsonify({"error": "No conversation found for that id."}), 404
                return jsonify(snapshot)

            if not _persistent_memory_allowed():
                # The other write path. Refused rather than silently dropped, so a client that
                # thinks it saved a conversation is told it did not.
                return jsonify({"error": "This server keeps conversations in-process only "
                                         f"({PERSISTENT_MEMORY_ENV}=0); nothing was saved.",
                                "reason": "persistence_disabled"}), 409
            body = request.get_json(silent=True)
            if not isinstance(body, dict):
                return jsonify({"error": "Body must be a conversation object."}), 400
            try:
                return jsonify(save_session_snapshot(memory_id, body))
            except ConversationDeleted:
                # A caller with no identity skipped assert_owner; the store refused instead.
                return jsonify({"error": "No conversation found for that id.",
                                "reason": "not_your_conversation"}), 404
            except SnapshotTooLarge as exc:
                # A real ceiling rather than a silent truncation: a conversation that came back
                # missing half its layers would look like data loss with no explanation.
                return jsonify({"error": str(exc), "reason": "conversation_too_large"}), 413
        finally:
            identity.reset_user(token)
    except PersistentMemoryDisabled:
        return jsonify({"error": "Conversations are not stored in local mode.",
                        "reason": "persistent_memory_disabled"}), 404
    except Exception as exc:  # noqa: BLE001
        logger.error("Error on conversation %s: %s", memory_id, exc, exc_info=True)
        return jsonify({"error": f"Internal server error: {exc}"}), 500


@app.route('/agent/conversations/<memory_id>', methods=['DELETE'])
def agent_conversation_delete(memory_id):
    """
    Delete one of the signed-in user's conversations, permanently.
    ---
    tags:
      - agent
    produces:
      - application/json
    parameters:
      - in: path
        name: memory_id
        type: string
        required: true
      - in: query
        name: files
        type: boolean
        required: false
        description: >-
          `1` deletes the files that the conversation uploaded or produced as well. Without it they are kept:
          a file id is a download link that other conversations and earlier answers may still use.
    responses:
      200:
        description: >-
          `{ deleted: true, memoryId, traces, files }`. The conversation (agent memory and the client's
          stored view) is gone, and so is every recorded turn of it (`traces` counts them).
          `files`, when asked for, counts the files that went with it.
      401:
        description: The access token expired. Refresh it and retry.
      403:
        description: >-
          Not signed in, not permitted, or a caller with no identity (dev, demo, the service
          key): with no owner to check against, nothing may be deleted.
      404:
        description: No such conversation, or it belongs to someone else.
    """
    try:
        try:
            user = _require_user()
        except identity.IdentityError as exc:
            return _identity_error_response(exc)
        if not deployment_mode.persistent_memory_allowed():
            return jsonify({"error": "Conversations are not stored in local mode.",
                            "reason": "persistent_memory_disabled"}), 404
        if not user:
            # GET and PUT let an anonymous caller through because they cannot destroy anything.
            # A delete with nobody to check ownership against would delete any conversation
            # whose id the caller holds, and an id is printed into every shared answer.
            return jsonify({"error": "Deleting a conversation needs a signed-in user.",
                            "reason": "identity_required"}), 403
        token = identity.set_user(user)
        try:
            try:
                # `allow_unowned=False` even while AGENT_TOKEN_STRICT=0. The migration window
                # keeps unowned legacy conversations READABLE by id; it was never meant to let a
                # caller destroy one that is not theirs. Unowned and unknown both land here.
                assert_memory_owner(memory_id, allow_unowned=False)
            except MemoryAccessDenied:
                logger.info("Conversation delete refused: %s is not this caller's", memory_id)
                return jsonify({"error": "No conversation found for that id.",
                                "reason": "not_your_conversation"}), 404
            gone = {}
            result = delete_conversation(memory_id)
            if result.get("deleted") and result.get("threadId"):
                # The agent's durable log of the conversation goes with it (stage 135). Scoped
                # while the owner is still set: the log is keyed by the owner's thread key.
                from agent_runtime import code_loop, conversation_log, session_memory, thread_scope

                thread_key = thread_scope.scoped(result["threadId"])
                conversation_log.delete(thread_key)
                # and so does this process's copy, which holds the turns' text too.
                session_memory.forget(thread_key)
                code_loop.THREADS.forget(thread_key)
                turn_jobs.forget(user, result["threadId"])
                if str(request.args.get("files") or "").strip().lower() in {"1", "true"}:
                    gone = {"files": delete_conversation_files(result["threadId"])["files"]}
        finally:
            identity.reset_user(token)
        if not result["deleted"]:
            return jsonify({"error": "No conversation found for that id."}), 404
        # Ids only: this line is the record that a deletion happened, not of what was deleted.
        logger.info("Conversation deleted: memory_id=%s owner=%s traces=%d files=%d",
                    memory_id, user.id, result["traces"], gone.get("files", 0))
        return jsonify({"deleted": True, "memoryId": memory_id, "traces": result["traces"], **gone})
    except PersistentMemoryDisabled:
        return jsonify({"error": "Conversations are not stored in local mode.",
                        "reason": "persistent_memory_disabled"}), 404
    except Exception as exc:  # noqa: BLE001
        logger.error("Error deleting conversation %s: %s", memory_id, exc, exc_info=True)
        return jsonify({"error": f"Internal server error: {exc}"}), 500


# Admins are role 2 (Admin) or 1 (Super admin) on the platform's scale, which runs backwards: a
# lower number is more privileged (agent_runtime/identity.py). Same rule as the platform
# backend's authorizeRole(Role.ADMIN).
ADMIN_ROLE = 2


def _require_admin():
    """``(user, None)`` for a signed-in admin, or ``(None, error_response)``."""
    try:
        user = _require_user()
    except identity.IdentityError as exc:
        return None, _identity_error_response(exc)
    if not user or getattr(user, "role", None) is None or int(user.role) > ADMIN_ROLE:
        # A service key identifies nobody, so it cannot be an admin either.
        return None, (jsonify({"error": "Forbidden", "reason": "admin_required"}), 403)
    return user, None


def _user_usage_view(user_id: str) -> dict:
    from agent_runtime import usage_limit

    return {
        "userId": user_id,
        "today": usage_limit.spent(user_id),
        "limits": usage_limit.limits_for(user_id),
        "defaultLimits": {"credits": usage_limit.credit_limit()},
        "override": usage_limit.override_for(user_id),
        "resetsAt": usage_limit.resets_at(),
        "recent": usage_limit.history(user_id, days=7),
    }


@app.route('/agent/usage', methods=['GET'])
def agent_usage_today():
    """The caller's remaining credit for today (stage 333).

    Signed in exactly as `/agent/chat/stream` is: `_require_user()` (the platform's token in token
    mode, or the caller the gateway forwarded), then the same API-key gate. The answer is the
    caller's own and names no one: `limit`, `spent` and `remaining` in credits, `limited`, `day`
    and `resetsAt`. `remaining` is null when no limit applies, which includes a caller identified
    by nobody (the service key, dev and local modes), whom the chat never limits.
    """
    try:
        user = _require_user()
    except identity.IdentityError as exc:
        return _identity_error_response(exc)
    try:
        _require_agent_chat_api_key(user)
    except PermissionError as exc:
        return jsonify({"error": str(exc)}), 403
    except RuntimeError:
        return jsonify({"error": "Server misconfiguration: API key not set"}), 500
    from agent_runtime import usage_limit

    owner = getattr(user, "id", None) if user is not None else None
    try:
        return jsonify(usage_limit.remaining(owner))
    except Exception:  # noqa: BLE001 - say it failed, never invent a number
        logger.warning("daily usage read failed", exc_info=True)
        return jsonify({"error": "Usage is unavailable right now."}), 503


# `<path:...>` because a CILogon id is a URL (`http://cilogon.org/serverE/users/1`). Encoded or
# not, it reaches the handler intact; two tests hold that.
@app.route('/agent/admin/users/<path:user_id>/usage', methods=['GET'])
def agent_admin_user_usage(user_id):
    """
    One user's agent usage today, their daily limits, and the last seven days. Admins only.
    ---
    tags:
      - admin
    produces:
      - application/json
    parameters:
      - in: path
        name: user_id
        type: string
        required: true
        description: >-
          The user's CILogon id (the platform's `openid`), URL-encoded, e.g.
          `http%3A%2F%2Fcilogon.org%2FserverE%2Fusers%2F443511`.
    responses:
      200:
        description: >-
          `{ userId, today: {credits, coins, usd, turns}, limits: {credits}, defaultLimits,
          override, resetsAt, recent: [{day, credits, coins, usd, turns}] }`. A limit of `null`
          means unlimited. The limit is one budget in credits: a credit is one NCSA Lumen coin or
          one dollar of OpenAI, and `credits` is `coins` + `usd`.
      401:
        description: The access token expired. Refresh it and retry.
      403:
        description: Not signed in as an Admin or Super admin (platform role 2 or lower).
    """
    _admin, error = _require_admin()
    if error:
        return error
    return jsonify(_user_usage_view(user_id))


@app.route('/agent/admin/users/<path:user_id>/usage', methods=['PUT'])
def agent_admin_user_usage_update(user_id):
    """
    Adjust one user's daily limits, or clear what they have spent today. Admins only.
    ---
    tags:
      - admin
    consumes:
      - application/json
    produces:
      - application/json
    parameters:
      - in: path
        name: user_id
        type: string
        required: true
        description: The user's CILogon id (the platform's `openid`), URL-encoded.
      - in: body
        name: body
        required: true
        schema:
          type: object
          properties:
            creditLimit:
              description: >-
                Daily credit limit for this user (Lumen coins plus OpenAI dollars): a number
                >= 0 (0 blocks the user), "unlimited", or null to return to the default. Omit to
                leave it unchanged.
            resetToday:
              type: boolean
              description: Forget what the user has spent today, so their next turn is allowed.
    responses:
      200:
        description: The user's usage after the change, in the GET response's shape.
      400:
        description: >-
          A limit that is not a number >= 0, null or "unlimited"; nothing to change; or the
          retired coinLimit/usdLimit.
      401:
        description: The access token expired. Refresh it and retry.
      403:
        description: Not signed in as an Admin or Super admin (platform role 2 or lower).
    """
    admin, error = _require_admin()
    if error:
        return error
    from agent_runtime import usage_limit

    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "The body must be a JSON object."}), 400
    retired = [k for k in ("coinLimit", "coin_limit", "usdLimit", "usd_limit") if k in body]
    if retired:
        # Two budgets became one on 2026-10-18; guessing which one a caller meant would set the
        # wrong limit without a word.
        return jsonify({"error": f"{retired[0]} is retired: the daily limit is one budget in "
                                 "credits (Lumen coins plus OpenAI dollars). Send creditLimit."}), 400
    changes = {}
    key = next((k for k in ("creditLimit", "credit_limit") if k in body), None)
    if key is not None:
        try:
            changes["credits"] = usage_limit.parse_limit(body[key])
        except (TypeError, ValueError) as exc:
            return jsonify({"error": f"{key}: {exc}"}), 400
    reset = bool(body.get("resetToday") or body.get("reset_today"))
    if not changes and not reset:
        return jsonify({"error": "Nothing to change: send creditLimit or resetToday."}), 400
    if changes:
        usage_limit.set_override(user_id, **changes)
    if reset:
        usage_limit.reset_today(user_id)
    # Who changed what, for the record. Ids and values only.
    logger.info("Usage limits changed by admin %s for %s: %s%s", admin.id, user_id,
                changes or "-", " (today reset)" if reset else "")
    return jsonify(_user_usage_view(user_id))


@app.route('/agent/conversations/<memory_id>/traces', methods=['GET'])
def agent_conversation_traces(memory_id):
    """
    The raw trace of every recorded turn in this conversation.
    ---
    tags:
      - agent
    parameters:
      - in: path
        name: memory_id
        required: true
        type: string
      - in: query
        name: traceId
        type: string
        description: >-
          Return this one turn with its full event list. Without it, a summary per turn and no
          events -- a conversation's traces are large, and a caller choosing which turn to look
          at should not have to download all of them to choose.
    produces:
      - application/json
    responses:
      200:
        description: >-
          `{ traces: [ { traceId, query, answer, model, provider, eventCount, createdAt } ] }`,
          or a single `{ traceId, events: [...] }` when `traceId` is given.
      404:
        description: No such conversation or trace, or it belongs to someone else.
    """
    try:
        try:
            user = _require_user()
        except identity.IdentityError as exc:
            return _identity_error_response(exc)
        if not deployment_mode.persistent_memory_allowed():
            return jsonify({"error": "No traces are recorded in local mode.",
                            "reason": "persistent_memory_disabled"}), 404
        token = identity.set_user(user)
        try:
            try:
                # Ownership is asserted on the CONVERSATION, not on the trace: the trace is a
                # property of the conversation and inherits its access, and checking the parent
                # means a trace can never be reachable by an id its conversation would refuse.
                assert_memory_owner(memory_id)
            except MemoryAccessDenied:
                logger.info("Traces refused: %s is not this caller's", memory_id)
                return jsonify({"error": "No conversation found for that id.",
                                "reason": "not_your_conversation"}), 404

            trace_id = (request.args.get("traceId") or "").strip()
            if trace_id:
                trace = get_turn_trace(trace_id)
                # The id embeds its conversation, but that is a convenience and not a check:
                # confirm the trace really belongs to the conversation just authorised.
                if not trace or trace.get("memory_id") != memory_id:
                    return jsonify({"error": "No trace found for that id."}), 404
                return jsonify(trace)

            limit = request.args.get("limit", type=int) or 20
            return jsonify({"traces": list_turn_traces(memory_id, limit=limit)})
        finally:
            identity.reset_user(token)
    except PersistentMemoryDisabled:
        return jsonify({"error": "No traces are recorded in local mode.",
                        "reason": "persistent_memory_disabled"}), 404
    except Exception as exc:  # noqa: BLE001
        logger.error("Error on traces for %s: %s", memory_id, exc, exc_info=True)
        return jsonify({"error": f"Internal server error: {exc}"}), 500


# ---------------------------------------------------------------------------
# User-authored examples for the Spatial Analysis tab (architecture stage 73)
# ---------------------------------------------------------------------------
# The rules (who sees what, the limits, where it is stored) live in agent_runtime/user_examples.py;
# these routes only establish the caller and translate. Identity first, then the key, exactly as
# the upload route does. Dev and demo identify nobody: such a caller lists the published examples
# and is refused anything that needs an owner, never handed one shared owner to write as.

def _examples_caller():
    """``(user, None)``, or ``(None, response)`` when the caller is refused outright."""
    try:
        user = _require_user()
    except identity.IdentityError as exc:
        return None, _identity_error_response(exc)
    try:
        _require_agent_chat_api_key(user)
    except PermissionError as exc:
        return None, (jsonify({"error": str(exc)}), 403)
    return user, None


def _example_error(exc: Exception):
    from agent_runtime import user_examples

    if isinstance(exc, user_examples.SignInRequired):
        # No identity at all: a reason the client can act on (it hides the authoring controls)
        # rather than prose it would have to match.
        return jsonify({"error": str(exc), "reason": "examples_need_sign_in"}), 403
    return jsonify({"error": str(exc)}), exc.status


def _example_form():
    """The definition and the uploads of a create or edit: multipart, with the definition as JSON
    in the ``example`` field, or a plain JSON body when no file is sent."""
    from agent_runtime import user_examples

    if request.mimetype == "multipart/form-data":
        raw = request.form.get("example") or "{}"
        try:
            data = json.loads(raw)
        except ValueError:
            raise user_examples.Invalid("the example field is not JSON")
        uploads = [(f.filename, f.stream) for f in _normalize_uploaded_files()]
    else:
        data = request.get_json(silent=True)
        uploads = []
    return data, uploads


@app.route('/agent/examples', methods=['GET', 'POST'])
def agent_examples():
    """
    List the examples this caller can open, or create one.
    ---
    tags:
      - agent
    consumes:
      - multipart/form-data
      - application/json
    produces:
      - application/json
    responses:
      200:
        description: >-
          GET: `{ mine, shared, published, canCreate, canShare, canModerate, limits }`. Each example is
          `{ id, source: "user", title, blurb, category, tags, steps: [{label, prompt}],
          files: [{name, bytes, url}], mine, visibility: private|link|published, published, version,
          shareToken? and listing? (owner only), createdAt, updatedAt }`, as the version this caller is
          shown. Outside token mode only the published examples are listed and `canCreate` is false.
      201:
        description: >-
          POST: the new example. Multipart with the definition as JSON in the `example` field
          (`{title, description, category, tags, steps}`) and the data files under `files`, or a
          JSON body for an example with no files.
      400:
        description: The definition is invalid; `error` names the field.
      403:
        description: "Not signed in (`reason: examples_need_sign_in` when the deployment identifies nobody)."
      413:
        description: A limit was reached (examples per account, files, total size).
    """
    from agent_runtime import user_examples

    user, refused = _examples_caller()
    if refused:
        return refused
    try:
        if request.method == "GET":
            groups = user_examples.list_for(user)
            return jsonify({
                **{k: [user_examples.view(e, user) for e in v] for k, v in groups.items()},
                "canCreate": user is not None,
                "canShare": access.may(user, "share"),
                "canModerate": access.may(user, "moderate"),
                "limits": user_examples.limits(),
            })
        data, uploads = _example_form()
        example = user_examples.create(user, data, uploads)
        logger.info("Example %s created with %d file(s)", example["id"], len(example["files"]))
        return jsonify(user_examples.view(example, user)), 201
    except user_examples.ExampleError as exc:
        return _example_error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.error("Error on examples: %s", exc, exc_info=True)
        return jsonify({"error": f"Internal server error: {exc}"}), 500


@app.route('/agent/examples/<example_id>', methods=['GET', 'PUT', 'DELETE'])
def agent_example(example_id):
    """
    Read, edit (owner) or delete (owner) one example.
    ---
    tags:
      - agent
    parameters:
      - in: path
        name: example_id
        type: string
        required: true
    responses:
      200:
        description: >-
          The example (GET, PUT), or `{deleted: true, id}`. PUT takes the same body as a create,
          plus `keepFiles` in the definition: the names of the current files to keep (omitted
          keeps them all). New uploads are added, replacing a kept file of the same name. An edit
          is a new version: of a published example, others go on seeing the version that a
          moderator approved until they approve another.
      404:
        description: No such example, or not one this caller may see or change.
    """
    from agent_runtime import user_examples

    user, refused = _examples_caller()
    if refused:
        return refused
    try:
        if request.method == "GET":
            return jsonify(user_examples.view(user_examples.get(user, example_id), user))
        if request.method == "DELETE":
            user_examples.delete(user, example_id)
            return jsonify({"deleted": True, "id": example_id})
        data, uploads = _example_form()
        keep = data.get("keepFiles") if isinstance(data, dict) else None
        if keep is not None and not isinstance(keep, list):
            raise user_examples.Invalid("keepFiles must be a list of file names")
        example = user_examples.update(user, example_id, data, keep, uploads)
        return jsonify(user_examples.view(example, user))
    except user_examples.ExampleError as exc:
        return _example_error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.error("Error on example %s: %s", example_id, exc, exc_info=True)
        return jsonify({"error": f"Internal server error: {exc}"}), 500


@app.route('/agent/examples/<example_id>/files/<name>', methods=['GET'])
def agent_example_file(example_id, name):
    """
    Download one data file of an example that the caller can see.

    `version` names an earlier version. The map UI fetches these and uploads them into the
    runner's own conversation through `/agent/files/upload`, exactly as it does a built-in
    example's static files, so the agent's file store and its owner scoping are not involved here
    at all.
    ---
    tags:
      - agent
    produces:
      - application/octet-stream
    responses:
      200:
        description: The file's bytes.
      404:
        description: No such example or file, or not one this caller may see.
    """
    from agent_runtime import user_examples

    user, refused = _examples_caller()
    if refused:
        return refused
    try:
        path = user_examples.file_path(example_id, name, user, request.args.get("version"))
    except user_examples.ExampleError as exc:
        return _example_error(exc)
    resp = send_file(path, as_attachment=True, download_name=name,
                     mimetype="application/octet-stream")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@app.route('/agent/examples/<example_id>/share', methods=['POST', 'DELETE'])
def agent_example_share(example_id):
    """
    Make (POST) or revoke (DELETE) the example's share link. Owner only.
    ---
    tags:
      - agent
    responses:
      200:
        description: >-
          POST: `{shareToken, example}`; the same token every time unless the body sets
          `rotate: true`, which replaces it and cuts off everyone the old link reached. The
          client builds the link (`?example=<token>` on its own page). DELETE: `{example}`.
      404:
        description: No such example, or not the caller's.
    """
    from agent_runtime import user_examples

    user, refused = _examples_caller()
    if refused:
        return refused
    try:
        if request.method == "POST":
            body = request.get_json(silent=True) or {}
            token = user_examples.share(user, example_id, rotate=bool(body.get("rotate")))
        else:
            user_examples.unshare(user, example_id)
            token = None
        example = user_examples.get(user, example_id)
        return jsonify({"shareToken": token, "example": user_examples.view(example, user)})
    except user_examples.ExampleError as exc:
        return _example_error(exc)


@app.route('/agent/examples/open', methods=['POST'])
def agent_example_open():
    """
    Open a share link.

    The body is `{token}`. It is kept out of the path, and so out of access logs.
    ---
    tags:
      - agent
    responses:
      200:
        description: The example, now in the caller's "Shared with me" list (unless it is theirs).
      403:
        description: Not signed in. Share links open for signed-in users only.
      404:
        description: The link names no example, or it was revoked.
    """
    from agent_runtime import user_examples

    user, refused = _examples_caller()
    if refused:
        return refused
    try:
        body = request.get_json(silent=True) or {}
        example = user_examples.open_shared(user, str(body.get("token") or ""))
        return jsonify(user_examples.view(example, user))
    except user_examples.ExampleError as exc:
        return _example_error(exc)


@app.route('/agent/examples/<example_id>/shared', methods=['DELETE'])
def agent_example_forget(example_id):
    """
    Take an example off the caller's "Shared with me" list. Its owner keeps it.
    ---
    tags:
      - agent
    responses:
      200:
        description: '`{removed: true, id}`'
      404:
        description: Not on the caller's list.
    """
    from agent_runtime import user_examples

    user, refused = _examples_caller()
    if refused:
        return refused
    try:
        user_examples.forget_shared(user, example_id)
        return jsonify({"removed": True, "id": example_id})
    except user_examples.ExampleError as exc:
        return _example_error(exc)


@app.route('/agent/examples/<example_id>/copy', methods=['POST'])
def agent_example_copy(example_id):
    """
    Copy an example that the caller can see into their own, private and with its files.

    `version` names another version than the one they are shown: a moderator copies the one they decide
    about, to run it.
    ---
    tags:
      - agent
    responses:
      201:
        description: The new example.
      404:
        description: No such example, or not one this caller may see.
      413:
        description: The caller already has the most examples one account may keep.
    """
    from agent_runtime import user_examples

    user, refused = _examples_caller()
    if refused:
        return refused
    try:
        example = user_examples.copy(user, example_id, request.args.get("version"))
        return jsonify(user_examples.view(example, user)), 201
    except user_examples.ExampleError as exc:
        return _example_error(exc)


def _personal_caller():
    """The examples caller, for the PERSONAL stores (skills, tools, rules, compute environment,
    switches): when nobody is signed in, the dev or local stand-in profile (AGENT_DEV_USER, stage
    126) owns them. Only these routes use it; conversations, files and examples keep
    _examples_caller, where "nobody" stays nobody."""
    user, refused = _examples_caller()
    if refused:
        return user, refused
    return (user if user is not None else identity.personal_user()), None


API_KEY_ADMIN = "api-key-admin"


def _admin_mode_caller():
    """``(owner, None)`` for whoever may start admin mode's runs, or ``(None, refusal)``: a signed-in
    admin in token mode, the developer in local mode, never demo mode (stage 168). In dev mode, an
    I-GUIDE account with the admin role or the deployment's API key (stage 172)."""
    if deployment_mode.is_demo():
        return None, (jsonify({"error": "Forbidden", "reason": "admin_mode_unavailable"}), 403)
    if deployment_mode.is_local():
        return "local-admin", None
    if deployment_mode.is_dev():
        return _dev_admin_caller()
    user, refused = _require_admin()
    if refused is not None:
        return None, refused
    return str(user.id), None


def _dev_admin_caller():
    """Dev mode identifies nobody for a turn, so admin mode reads the caller's platform token itself.

    An admin's token names them, and their runs are theirs. Otherwise the API key admits, and its
    runs belong to one owner, because a key says only "someone who has the key". The key admits
    only when one is configured: dev mode with no key leaves chat open, and must not leave admin
    mode open with it. A token that fails to verify does not stop a caller who also has the key."""
    refusal = (jsonify({"error": "Forbidden", "reason": "admin_required"}), 403)
    token = _extract_user_token()
    if token:
        try:
            user = identity.identify(token)
        except identity.IdentityError as exc:
            if not _service_key_presented():
                return None, _identity_error_response(exc)
        else:
            if getattr(user, "role", None) is not None and int(user.role) <= ADMIN_ROLE:
                return str(user.id), None
    if _service_key_presented():
        return API_KEY_ADMIN, None
    return None, refusal


# Admin mode's runs (stage 168): a task becomes a draft pull request when the host's gate passes.
from api.admin_routes import make_blueprint as _admin_changes_blueprint  # noqa: E402

app.register_blueprint(_admin_changes_blueprint(_admin_mode_caller))


# Who may do what (stage 365): someone asks for access, and an admin names people.
from api.access_routes import make_blueprint as _access_blueprint  # noqa: E402

app.register_blueprint(_access_blueprint(_signed_in, _require_admin))
# Users' skills (architecture stage 115): the routes live in api/skill_routes.py, so the gateway
# can move them whole; the caller is established as the examples routes establish it.
from api.skill_routes import make_blueprint as _skills_blueprint  # noqa: E402

app.register_blueprint(_skills_blueprint(_personal_caller))
# What users share with everyone, of any kind, and the moderators' queue (stage 367).
from api.catalogue_routes import make_blueprint as _catalogue_blueprint  # noqa: E402

app.register_blueprint(_catalogue_blueprint(_personal_caller))
# A user's own rules (stage 119), the same way.
from api.rules_routes import make_blueprint as _rules_blueprint  # noqa: E402

app.register_blueprint(_rules_blueprint(_personal_caller))
# Each user's compute environment (stage 124), the same way.
from api.compute_env_routes import make_blueprint as _compute_env_blueprint  # noqa: E402

app.register_blueprint(_compute_env_blueprint(_personal_caller))
# Each user's on/off switches on built-in tools (stage 125), the same way.
from api.plugin_prefs_routes import make_blueprint as _plugin_prefs_blueprint  # noqa: E402

app.register_blueprint(_plugin_prefs_blueprint(_personal_caller))


@app.route("/agent/plugins/<plugin_id>/run", methods=["POST"])
@pause.answering()
def run_panel_tool(plugin_id: str):
    """A panel button that runs one of its plugin's own tools (stage 187,
    ``agent_runtime/panel_run.py``). ``{tool, args, threadId, approve?}``: only a call a button
    declares runs, for the caller's own conversation, through the agent's own path (guards, the
    turn log, the ledger). Answers ``{status: ran|refused|ask, ...}``."""
    from agent_runtime import panel_run, thread_scope

    user, refused = _examples_caller()
    if refused:
        return refused
    data = request.get_json(silent=True) or {}
    thread_id = data.get("threadId") if isinstance(data, dict) else None
    if not isinstance(thread_id, str) or not thread_id.strip():
        return jsonify({"error": "a panel run belongs to a conversation: send threadId"}), 400
    try:
        # A conversation that is not the caller's is a 404, as for a turn (S9.14).
        _assert_chat_memory_owner({"thread_id": thread_id,
                                   "use_persistent_memory": _persistent_memory_allowed()})
    except MemoryAccessDenied:
        return jsonify({"error": "Conversation not found"}), 404
    if paused := pause.refusal():
        return paused
    user_token = identity.set_user(user)
    session_token = set_file_store_session(thread_id)
    try:
        tool, args = str(data.get("tool") or ""), data.get("args") or {}
        with (nullcontext() if panel_run.only_looks(plugin_id, tool, args)
              else turn_control.in_own_place(user.id if user else None)):
            out = panel_run.run(plugin_id, tool, args,
                                thread_id=thread_scope.scoped(thread_id),
                                approve=data.get("approve") is True)
    except turn_control.TooManyTurns as exc:
        return jsonify({"error": str(exc), "reason": "busy"}), 503
    except panel_run.PanelRunError as exc:
        return jsonify({"error": str(exc), **({"reason": exc.reason} if exc.reason else {})}), exc.status
    except Exception as exc:  # noqa: BLE001
        logger.error("Panel run failed: %s", exc, exc_info=True)
        return jsonify({"error": f"Internal server error: {exc}"}), 500
    finally:
        reset_file_store_session(session_token)
        identity.reset_user(user_token)
    return jsonify(out)


# The turns a page left, read again from any point (stage 361).
app.register_blueprint(turn_jobs.make_blueprint())
# Gateway G3a: the internal turn route, present only with AGENT_GATEWAY_TOKEN set.
app.register_blueprint(_internal_routes.make_blueprint(lambda: agent_chat_stream()))


@app.route('/agent/plugins', methods=['GET'])
def agent_plugins():
    """
    List the agent's plugins: what each one is, whether it is on, and the tools it binds.
    ---
    tags:
      - agent
    produces:
      - application/json
    responses:
      200:
        description: >-
          Read-only. One row per plugin, loaded or not: `state` is `on`, `off` (loaded, but its
          gate is closed or a setting it needs is missing here; `note` says which) or `disabled`
          (the deployment's profile or AGENT_PLUGINS_DISABLED leaves it out). `when` says on which
          turns an `on` plugin binds, `tools` are the tool names it binds, and `loops` the agents it
          binds to. `events` are those that it sends on a turn's stream, and `request_fields` the
          fields of a chat request that it reads. With `?brief=1` only the ids and whether each is
          loaded, which is quick. Nothing here changes what is loaded: that takes the setting and a
          restart.
        schema:
          type: object
          properties:
            plugins:
              type: array
              items:
                type: object
            counts:
              type: object
    """
    from agent_runtime.plugins import catalog

    try:
        if request.args.get("brief"):
            # Which plugins are loaded and which left out, read off the registry with nothing
            # resolved (stage 158): what the page asks before it assembles itself. The full list
            # resolves every plugin's tools and took 0.9 s when its cache was cold.
            return jsonify(catalog.brief())
        return jsonify(catalog.describe())
    except Exception as exc:  # never let the list break the settings panel
        logger.warning("plugin list unavailable: %s", exc)
        return jsonify({"plugins": [], "counts": {}, "error": str(exc)})


@app.route('/agent/models', methods=['GET'])
def agent_models():
    """
    List the chat models a request may select, per provider.
    ---
    tags:
      - agent
    produces:
      - application/json
    responses:
      200:
        description: >-
          Selectable models. `default` is what a request with no `model`/`provider` uses.
          AnvilGPT's list is fetched live from its own
          /api/models, so an id it no longer serves is never offered; `stale: true` on a
          provider means that fetch failed and known ids are being shown instead. AnvilGPT
          models that cannot make a structured tool call are left out of `models` and listed
          under `hidden`, each with the reason, because the agent binds tools on every step.
          NCSA Lumen is listed in dev and local mode only, since its calls spend the key
          owner's coins.
        schema:
          type: object
          properties:
            default:
              type: object
            providers:
              type: array
              items:
                type: object
    """
    from agent_runtime.executor_factory import list_available_models

    try:
        catalogue = list_available_models()
    except Exception as exc:  # never let a catalogue lookup break the page
        logger.warning("model catalogue unavailable: %s", exc)
        catalogue = {"default": {"provider": "openai", "model": "gpt-4o-2024-11-20"},
                     "providers": [], "error": str(exc)}
    return jsonify(catalogue)


@app.route('/agent/files/upload', methods=['POST'])
def upload_agent_files():
    """
    Upload one or more files for the agent to inspect.

    The returned `file_id` values can be passed to `/agent/chat` or
    `/agent/chat/stream` via the JSON field `fileIds`.

    Send the conversation's `threadId` with the upload, the same one its chat turns send. It
    stamps the file with that conversation, so `list_conversation_files` lists it there and
    other conversations cannot find it by name. Without one the file is stored with no
    conversation, as every upload was before the field existed.

    ---
    tags:
      - Agent Files
    consumes:
      - multipart/form-data
    produces:
      - application/json
    parameters:
      - in: formData
        name: file
        type: file
        required: false
        description: Single file upload.
      - in: formData
        name: files
        type: file
        required: false
        description: Multi-file upload (repeat this field per file).
      - in: formData
        name: threadId
        type: string
        required: false
        description: The conversation these files belong to, as sent on its chat turns. `thread_id` is accepted too, and either may be sent in the query string instead; the form wins.
    responses:
      200:
        description: Upload succeeded.
        schema:
          type: object
          properties:
            files:
              type: array
              items:
                type: object
                properties:
                  file_id:
                    type: string
                    example: file_0123456789ab
                  filename:
                    type: string
                    example: data.csv
                  kind:
                    type: string
                    example: upload
                  size_bytes:
                    type: integer
                    example: 1234
                  download_url:
                    type: string
                    example: /agent/files/file_0123456789ab/download
                  session:
                    type: string
                    example: agent-thread-1
                    description: The conversation the file was stamped with; null when no `threadId` was sent.
            count:
              type: integer
              example: 2
      400:
        description: No files provided or invalid request.
      413:
        description: >-
          `reason` says which limit. `too_large`: the files are larger than one upload may be (`max_upload_mb`
          of `/agent/ui-config`). `storage_full`: the account has no room left; `error` says how to make some.
          Nothing of the upload was stored.
      500:
        description: Internal server error.
    """
    try:
        # This endpoint had NO guard of any kind — not identity, not even the API key — so the
        # deployed server accepted uploads from anyone who could reach it, and the files landed
        # in a store the download endpoint then served. Measured live before this fix: a keyless
        # POST returned 200.
        #
        # Identity first, then the key, exactly as the chat endpoints do: a signed-in caller is
        # already a credential, and running the key gate first refuses them for lacking one they
        # have no way to supply.
        try:
            _upload_user = _require_user()
        except identity.IdentityError as exc:
            return _identity_error_response(exc)
        try:
            _require_agent_chat_api_key(_upload_user)
        except PermissionError as exc:
            return jsonify({"error": str(exc)}), 403
        except RuntimeError as exc:
            logger.error("Agent file upload API key misconfigured: %s", exc)
            return jsonify({"error": "Server misconfiguration: API key not set"}), 500

        files = _normalize_uploaded_files()
        if not files:
            return jsonify({"error": "No files uploaded. Use form field `file` or `files`."}), 400

        # Bound so save_uploaded_file stamps the owner. Without this every upload was written
        # owner_id: None, which made AGENT_TOKEN_STRICT=1 unreachable in practice: a user could
        # not download their own attachment.
        _upload_token = identity.set_user(_upload_user)
        # And the conversation, for the same reason one axis over. Without it every upload was
        # written session: None, the legacy pool, so list_conversation_files never listed one,
        # not even where it was made, and in dev/demo any conversation found it by name.
        #
        # No thread id leaves the record exactly as it was before: there is no conversation to
        # name, a minted one would hide the file from the conversation that later attaches it,
        # and refusing would break every client that does not send one yet.
        thread_id = _upload_thread_id()
        _session_token = set_file_store_session(thread_id)
        try:
            require_room(sum(upload_bytes(f) for f in files))      # all of them, or none
            uploaded = [save_uploaded_file(file_storage) for file_storage in files]
            # What the loaded plugins add to each record (the map's id for its preview of the
            # upload, stage 157).
            for record in uploaded:
                if isinstance(record, dict):
                    _plugins.registry().add_upload_fields(record)
        finally:
            reset_file_store_session(_session_token)
            identity.reset_user(_upload_token)
        if not thread_id:
            # Counted, because this fallback can only be tightened once nothing relies on it.
            logger.info("Upload with no thread id: %d file(s) stored with no conversation",
                        len(uploaded))
        return jsonify({"files": uploaded, "count": len(uploaded)}), 200
    except StoreFull as e:
        return jsonify({"error": str(e), "reason": "storage_full"}), 413
    except ValueError as e:
        logger.error(f"Agent file upload validation error: {str(e)}")
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error uploading agent files: {str(e)}", exc_info=True)
        return jsonify({"error": f"Internal server error: {str(e)}"}), 500


# The largest .geojson the download route reads into memory to make strict. Map layers are far
# smaller (the layer tools cap their features); a bigger file is sent as stored, and the map says
# so if it cannot parse it.
_STRICT_GEOJSON_MAX_BYTES = 64 * 1024 * 1024


@app.route('/agent/files/<file_id>/download', methods=['GET'])
def download_agent_file(file_id):
    """Download one file of the caller's, uploaded or made by the agent.

    This is where a `download_url` leads. Where people sign in, a file is its owner's alone. Pictures
    come so that a page can show them, everything else as an attachment.
    ---
    tags:
      - Agent Files
    produces:
      - application/octet-stream
    parameters:
      - in: path
        name: file_id
        type: string
        required: true
      - in: query
        name: download
        type: string
        description: With `1`, a picture comes as an attachment too.
    responses:
      200:
        description: The file.
      404:
        description: No such file, or not one of the caller's.
    """
    try:
        # Identity matters here as much as on /agent/chat, and for a while it was missing: this
        # endpoint served ANY file to ANYONE who could guess or be handed an id, which also made
        # every download_url in an answer a permanent public link.
        try:
            _download_user = _require_user()
        except identity.IdentityError as exc:
            return _identity_error_response(exc)
        _download_token = identity.set_user(_download_user)
        try:
            record = require_file_record(file_id)
            # Unowned records are readable only while the backfill is still running
            # (AGENT_TOKEN_STRICT=0). Once strict, a file nobody owns is a file nobody reads.
            if not file_store_may_read(record, allow_unowned=not _token_strict()):
                # 404 rather than 403: a 403 would confirm that this id exists, turning the
                # endpoint into an oracle for enumerating other people's files. The words are an
                # unknown id's too, from require_file_record: different words confirmed it as well.
                # Another user's file never gets here; require_file_record has already refused it.
                logger.info("Download refused: %s has no owner, and this deployment is strict", file_id)
                return jsonify({"error": f"unknown file_id: {file_id}"}), 404
            path = resolve_file_id(file_id)
        finally:
            identity.reset_user(_download_token)
        mimetype = None
        suffix = Path(record.get("filename", "")).suffix.lower()
        image_types = {
            ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".webp": "image/webp", ".svg": "image/svg+xml",
            ".bmp": "image/bmp", ".avif": "image/avif",
        }
        if suffix == ".csv":
            mimetype = "text/csv"
        elif suffix == ".json":
            mimetype = "application/json"
        elif suffix in image_types:
            mimetype = image_types[suffix]
        elif suffix in {".txt", ".md", ".py"}:
            mimetype = "text/plain"
        # Raster images are previewable inline (so an <img>/new-tab view renders instead of
        # forcing a download); everything else, and any explicit ?download=1, is an attachment.
        # SVG is EXCLUDED from inline: it can carry script that executes on top-level navigation
        # (stored XSS). An <img src> still renders an SVG fine; only a direct tab-open would have
        # run it — and that now downloads instead.
        inline_ok = suffix in image_types and suffix != ".svg"
        force_download = request.args.get("download") in ("1", "true", "yes")
        body = path
        if suffix == ".geojson" and path.stat().st_size <= _STRICT_GEOJSON_MAX_BYTES:
            # Every map layer is fetched through here and parsed with JSON.parse, which throws on
            # the NaN/Infinity tokens Python's json writes. Fixed at serve time rather than in
            # each producer, so a code peer's raw file, any tool's output and the files already
            # in the store are covered too (the r59 route, 2026-10-17). The stored bytes are left
            # as they are; only what is sent changes.
            fixed, nulled = strict_json_bytes(path.read_bytes())
            if fixed is not None:
                logger.info("Served %s with %d non-finite value(s) written as null", file_id, nulled)
                body = io.BytesIO(fixed)
        resp = send_file(body, as_attachment=(force_download or not inline_ok),
                         download_name=record.get("filename") or path.name, mimetype=mimetype)
        # Never let a browser content-sniff a stored file into an executable type.
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp
    except ValueError as e:
        logger.error(f"Agent file download validation error: {str(e)}")
        return jsonify({"error": str(e)}), 404
    except Exception as e:
        logger.error(f"Error downloading agent file {file_id}: {str(e)}", exc_info=True)
        return jsonify({"error": f"Internal server error: {str(e)}"}), 500


@app.route('/query', methods=['POST'])
@require_api_key
def query():
    """
Main RAG pipeline endpoint with LLM routing and optional reranking.

This endpoint accepts a natural language query and executes the full
retrieval-augmented generation (RAG) pipeline, including:
- retriever selection / routing
- optional LLM-based reranking
- context assembly
- answer synthesis
- trace and provenance collection

---
tags:
  - RAG
  - Query
consumes:
  - application/json
produces:
  - application/json

parameters:
  - in: body
    name: body
    required: true
    schema:
      type: object
      required:
        - user_input
      properties:
        user_input:
          type: string
          description: Natural language query from the user.
          example: "What is telecoupling in sustainability science?"
        memory_id:
          type: string
          nullable: true
          description: Optional session or memory identifier for conversational context.
          example: "session-abc123"
        params:
          type: object
          description: Parameters controlling retrieval and generation behavior.
          properties:
            top_k:
              type: integer
              default: 8
              description: Number of documents to retrieve.
            max_context_tokens:
              type: integer
              default: 6000
              description: Maximum token budget for assembled context.
            enable_llm_reranker:
              type: boolean
              default: true
              description: Whether to apply an LLM-based reranker to retrieved documents.
        session_context:
          type: object
          description: Arbitrary session-level context passed to the pipeline.
          example: {}
        recent_k:
          type: integer
          description: Number of recent conversational turns to include.
          example: 5
        extra_state:
          type: object
          description: Optional additional state injected into the pipeline.
          example: {}

responses:
  200:
    description: Query processed successfully.
    schema:
      type: object
      properties:
        answer:
          type: string
          description: Final composed answer generated by the RAG pipeline.
        message_id:
          type: string
          description: Unique identifier for this query-response pair.
        elements:
          type: array
          description: Retrieved and formatted evidence elements.
          items:
            type: object
        count:
          type: integer
          description: Number of retrieved evidence elements.
        retrievalSteps:
          type: array
          description: Retrieval routing and decision trace.
          items:
            type: object
        reactHistory:
          type: array
          description: ReAct-style reasoning or planner trace, if available.
          items:
            type: object

  400:
    description: Invalid request (e.g., missing user_input).
    schema:
      type: object
      properties:
        error:
          type: string

  500:
    description: Internal server error during pipeline execution.
    schema:
      type: object
      properties:
        error:
          type: string
"""
    try:
        data = request.get_json() or {}
        user_input = data.get('user_input')

        if not user_input:
            return jsonify({"error": "user_input is required"}), 400

        logger.info(f"Processing query: {user_input[:100]}...")

        result = run_pipeline(
            user_input=user_input,
            memory_id=data.get('memory_id'),
            params=_pipeline_params(data),
            session_context=data.get('session_context', {}),
            recent_k=data.get('recent_k'),
            extra_state=data.get('extra_state', {})
        )
        response = _pipeline_response(result)

        logger.info(f"Query processed successfully. Retrieved {response['count']} documents.")
        return jsonify(response), 200

    except ValueError as e:
        logger.error(f"Validation error: {str(e)}")
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error processing query: {str(e)}", exc_info=True)
        return jsonify({"error": f"Internal server error: {str(e)}"}), 500


@app.route('/agent/chat', methods=['POST'])
@pause.answering()
def agent_chat():
    """Run one turn of the agent and answer when it is done.

    This takes the same request as `POST /agent/chat/stream`, where its fields are explained, and
    answers with what that stream's `result` event carries. `turnKey` and `agentDev` belong to the
    stream and are not read here. A turn can take minutes, so use the stream where something on the way
    closes a connection that says nothing.
    ---
    tags:
      - Agent Chat
    parameters:
      - in: header
        name: X-API-KEY
        type: string
        description: This deployment's key, where it has one and the caller is not signed in.
      - in: body
        name: body
        required: true
        schema:
          $ref: '#/definitions/AgentChatRequest'
    responses:
      200:
        description: The turn is done.
        schema:
          $ref: '#/definitions/AgentChatResult'
      400:
        description: >-
          The body is not a JSON object, has no `userQuery`, or has a field that cannot be read. `error`
          says which.
      401:
        description: The sign-in has expired (`reason` is `token_expired`). Get a new token and ask again.
      403:
        description: Not signed in, not allowed, or a wrong key. `reason` or `error` says which.
      404:
        description: The caller has no conversation with this `memoryId` (`not_your_conversation`).
      429:
        description: The caller's use for today is spent (`daily_limit`). `resets_at` says when the next day begins.
      500:
        description: The turn failed. `error` says how, sometimes with `diagnostics`.
      503:
        description: >-
          The agent is being updated and takes no new question now (`code` is `being_updated`). Nothing
          was begun, so send the same request again, after the seconds that `Retry-After` names.
    """
    try:
        # Identity first: it can satisfy the credential check on its own, and running the key
        # gate ahead of it refuses a signed-in visitor before anyone asks who they are.
        try:
            _request_user = _require_user()
        except identity.IdentityError as exc:
            return _identity_error_response(exc)

        try:
            _require_agent_chat_api_key(_request_user)
        except PermissionError as exc:
            return jsonify({"error": str(exc)}), 403
        except RuntimeError as exc:
            logger.error("Agent chat API key misconfigured: %s", exc)
            return jsonify({"error": "Server misconfiguration: API key not set"}), 500

        data = _chat_request_body()
        normalized = _normalize_agent_chat_request(data)
        user_query = normalized["user_query"]
        if not user_query:
            return jsonify({"error": "Missing userQuery in request body."}), 400

        _limit_refusal = _daily_limit_refusal(_request_user)
        if _limit_refusal:
            return jsonify(_limit_refusal), 429
        if paused := pause.refusal():
            return paused

        logger.info(f"Processing agent chat: {user_query[:100]}...")
        # Bind the conversation for the whole turn, so every file a tool writes records who
        # wrote it and every lookup sees this conversation's files first. Set at the EDGE
        # because nothing deeper knows what a session is. JWT will change where this id comes
        # from, not what it does with it.
        _session_token = set_file_store_session(normalized.get("thread_id"))
        _user_token = identity.set_user(_request_user)
        _chat_only_token = set_chat_only(_request_chat_only(data))
        _validation_token = set_validation(requested_validation(data))
        _loop_token = single_loop.set_requested(single_loop.requested(data))
        # Each plugin's request fields (the map's state): bound by the plugin, named by none here.
        _plugin_request_undo = _plugins.registry().bind_request(data)
        _create_token = create_mode.set_on(create_mode.requested(data))
        try:
            # Checked INSIDE the identity binding: assert_owner reads the caller from the same
            # ContextVar everything else does, so before this line it would see nobody and wave
            # every conversation through.
            try:
                _assert_chat_memory_owner(normalized)
            except MemoryAccessDenied:
                # 404 for the same reason the download endpoint uses it: a 403 confirms the
                # conversation exists, and a memory_id is the only thing guarding it.
                logger.info("Chat refused: memory %s is not this caller's",
                            normalized.get("memory_id") or normalized.get("thread_id"))
                return jsonify({"error": "No conversation found for that id.",
                                "reason": "not_your_conversation"}), 404
            raw = run_agent_chat(
                user_input=user_query,
                thread_id=normalized.get("thread_id"),
                memory_id=normalized.get("memory_id"),
                conversation_name=normalized.get("conversation_name"),
                recent_k=normalized.get("recent_k"),
                tool_strategy=normalized.get("tool_strategy", "granular"),
                include_mcp_tools=bool(normalized.get("include_mcp_tools", False)),
                mcp_modules=_parse_mcp_modules(normalized.get("mcp_modules")),
                enabled_search_methods=_parse_enabled_search_methods(normalized.get("enabled_search_methods")),
                use_persistent_memory=(bool(normalized.get("use_persistent_memory", True))
                                       and deployment_mode.persistent_memory_allowed()),
                smart_tool_routing=bool(normalized.get("smart_tool_routing", True)),
                forced_intent=normalized.get("forced_intent"),
                file_ids=normalized.get("file_ids"),
                skill_roots=normalized.get("skill_roots"),
                verbose=bool(normalized.get("verbose", False)),
                code_exec=normalized.get("code_exec"),
                unified_peer=normalized.get("unified_peer"),
                llm_provider=normalized.get("llm_provider"),
                llm_model=normalized.get("llm_model"),
                reasoning_effort=normalized.get("reasoning_effort"),
                rewind_to=normalized.get("rewind_to"),
            )
            return jsonify(_format_agent_chat_result(raw)), 200
        finally:
            reset_file_store_session(_session_token)
            identity.reset_user(_user_token)
            reset_chat_only(_chat_only_token)
            reset_validation(_validation_token)
            single_loop.reset_requested(_loop_token)
            _plugin_request_undo()
            create_mode.reset(_create_token)
    except ValueError as e:
        logger.error(f"Agent chat validation error: {str(e)}")
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error processing agent chat: {str(e)}", exc_info=True)
        payload = {"error": f"Internal server error: {str(e)}"}
        diagnostics = getattr(e, "diagnostics", None)
        if diagnostics:
            payload["diagnostics"] = diagnostics
            diagnostic_text = diagnostics.get("readable_trace") if isinstance(diagnostics, dict) else None
            if diagnostic_text:
                payload["diagnosticText"] = diagnostic_text
        return jsonify(payload), 500


@app.route('/agent/chat/cancel', methods=['POST'])
def agent_chat_cancel():
    """Stop a running turn.

    The turn is named by the `turn_id` that its stream's `turn` event has. A model call that is under way
    is given up at once, and code that runs is ended, in the sandbox and on the user's JupyterHub. Any
    other tool is given three seconds to finish and is then left behind. Its result is not used, and until
    it has ended it counts as one of the turns that its user may run at once. The stream then sends
    `cancelled` and a `result` that says so. Only the person who started a turn can stop it.
    ---
    tags:
      - Agent Chat
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - turnId
          properties:
            turnId:
              type: string
    responses:
      200:
        description: The turn was told to stop.
      404:
        description: No running turn of the caller's has that id (`no_such_turn`). It may have ended already.
    """
    try:
        _request_user = _require_user()
    except identity.IdentityError as exc:
        return _identity_error_response(exc)
    try:
        _require_agent_chat_api_key(_request_user)
    except PermissionError as exc:
        return jsonify({"error": str(exc)}), 403
    except RuntimeError:
        return jsonify({"error": "Server misconfiguration: API key not set"}), 500
    data = request.get_json(silent=True) or {}
    turn_id = str(data.get("turnId") or data.get("turn_id") or "").strip()
    outcome = turn_control.request_cancel(
        turn_id, getattr(_request_user, "id", None) if _request_user else None)
    if outcome == "cancelled":
        logger.info("Turn %s stopped on request", turn_id[:12])
        return jsonify({"cancelled": True, "turnId": turn_id})
    if outcome == "not_yours":
        logger.info("Refused to stop turn %s: another caller's", turn_id[:12])
    # Same answer for both: a turn that is not yours does not exist as far as you can tell.
    return jsonify({"cancelled": False, "reason": "no_such_turn"}), 404


@app.route('/agent/chat/stream', methods=['POST'])
def agent_chat_stream():
    """Run one turn of the agent and stream what it does.

    The answer is a stream of server-sent events: blocks of `event: <name>` and `data: <JSON>`, each
    followed by a blank line, and a comment (`: keepalive`) now and then while nothing happens. A turn
    takes from a few seconds to many minutes, and it ends with `result` or with `error`. The smallest
    request is `{"userQuery": "Which counties in Illinois have the most dams?"}`. `POST /agent/chat`
    takes the same request and answers once, with what `result` carries.

    **Conversations.** Send a `threadId` of your own making with every turn. A new one begins a
    conversation, and the same one goes on with it. `memoryId` is for a conversation that is stored
    already: its id is in `result` and in `GET /agent/conversations`. When the caller is signed in, one
    that is new or belongs to somebody else is refused (`not_your_conversation`).

    **Files.** Upload them first (`POST /agent/files/upload`) and send their ids in `fileIds`. They stay
    with the conversation, so later turns need not name them again. The files that a turn makes are in
    the results of its tools: every object with a `file_id`, a `filename` and a `download_url` is one. A
    tool's result is JSON inside a text, so parse the texts too. In `result` they are at
    `agent_result.orchestration_result.analysis_results.tool_results[].content`.

    **Stop, and coming back.** `POST /agent/chat/cancel` ends a turn by the id in its `turn` event. A
    turn also ends when its client goes away, unless the request had a `turnKey`. Then it runs to its
    end, its events carry their numbers (`id:`), and
    `GET /agent/chat/turns/<turnKey>/events?after=<number>` goes on from there.

    **Events.** More may come, so ignore those that you do not know.

    - `status`: the next step in words (`status`). With a `message`, the turn waits for a free place.
    - `turn`: the turn's id (`turn_id`), by which it can be stopped.
    - `node`: a stage begins or ends: `type` (`node_started`, `node_completed`), `stage`, and a
      `message` to show.
    - `routing`: what the turn begins with (`type` is `initialized`), and with `agentDev` the way that
      it took (`route_trace`).
    - `code_progress`: code runs in the sandbox: `stage` (`started`, `running`, `finished`),
      `elapsed_s`, `timeout_s`, and its `purpose`.
    - `code_review`: what a second model says about that code while it runs: `verdict` and `message`.
    - `question`: the turn ends by asking the user something: `question`, `options`, and for an approval
      the `call` that waits for it. The next turn's `userQuery` is the reply.
    - `answer`: the answer as it was written (`type` is `completed`), then as it is kept (`result`).
    - `result`: the turn is done. Its fields are those of `AgentChatResult`, at the end of this page.
    - `cancelled`: the turn was stopped (`reason`). A `result` that says so follows.
    - `error`: the turn could not be done. `error` says why in words.
    - `search`, `analysis`: with `agentDev`, a tool's call, result or failure: `type` (`tool_call`,
      `tool_result`, `tool_error`), and in `detail` its `name`, `args`, `content`, and what it does in
      words (`phrase`).
    - `agent_trace`: with `agentDev`, the same calls and the model's own steps, in order.

    A plugin of the deployment may send events and read request fields of its own, such as the map's
    `map_layer`. `GET /agent/plugins` names them (`events`, `request_fields`).

    **Errors.** Some faults of a request are answered with a status before the stream begins (below),
    the others by its `error` event. Its `code` is `busy` (too many turns at once), `llm_transient`,
    `backend_unreachable`, `internal_error` or `turn_cut` (the server restarted), and then the same
    request may be sent again (`retryable`). With `invalid_request` or `llm_unauthenticated` that does
    not help. Instead of a code there may be a `reason`: `not_your_conversation`, or `daily_limit` with
    the time at which the caller's next day begins (`resets_at`).
    ---
    tags:
      - Agent Chat
    consumes:
      - application/json
    produces:
      - text/event-stream
    parameters:
      - in: header
        name: X-API-KEY
        type: string
        description: This deployment's key, where it has one and the caller is not signed in.
      - in: body
        name: body
        required: true
        description: >-
          "Model" explains the fields. Each may also be written in snake_case (`thread_id`); where a
          request has both, the camelCase one counts. A field that is left out or null takes its
          default. Older clients may still send `toolStrategy`, `smartToolRouting`, `forcedIntent` and
          `verbose`, which change nothing.
        schema:
          $ref: '#/definitions/AgentChatRequest'
    responses:
      200:
        description: The turn's events. This is a short turn on an uploaded file, its long parts cut.
        schema:
          type: string
          example: |
            event: status
            data: {"status": "Agent chat started"}

            event: turn
            data: {"turn_id": "2688754f915a4248b4125354d8afbd7d"}

            event: node
            data: {"type": "node_started", "stage": "analyze", "node": "analyze", "agent": "orchestrator_agent", "message": "Working with its tools", "detail": {}}

            event: node
            data: {"type": "node_started", "stage": "synthesize", "node": "synthesize", "agent": "orchestrator_agent", "message": "Composing answer", "detail": {}}

            event: answer
            data: {"type": "result", "answer": "The file has two dams.", "detail": {}}

            event: result
            data: {"answer": "The file has two dams.", "message_id": "623ca4f4-6f8f-46d9-9ff4-ba9e4077ff33", "threadId": "my-conversation-1", "memoryId": "my-conversation-1", "fileIds": ["file_2488a3d0a8af"], "agent_result": {}}
      400:
        description: >-
          The body is not a JSON object, `rewindTo` or `turnKey` is malformed, or the request has
          `filePaths`, which is no longer read. `error` says which.
      401:
        description: The sign-in has expired (`reason` is `token_expired`). Get a new token and ask again.
      403:
        description: Not signed in, not allowed, or a wrong key. `reason` or `error` says which.
      404:
        description: The `turnKey` names a turn of somebody else.
      503:
        description: >-
          The agent is being updated and takes no new question now (`code` is `being_updated`). Nothing
          was begun, so send the same request again, after the seconds that `Retry-After` names.
    definitions:
      AgentChatRequest:
        type: object
        required:
          - userQuery
        example:
          userQuery: Which counties in Illinois have the most dams?
          threadId: my-conversation-1
        properties:
          userQuery:
            type: string
            description: What the user asks. The only field that a request needs. Also read as `user_input`.
          threadId:
            type: string
            description: The conversation, by an id of your own making.
          memoryId:
            type: string
            description: A stored conversation, by the id that its `result` has. Not needed beside a `threadId`.
          conversationName:
            type: string
            description: A name for the stored conversation, read when the request has neither id.
          recentK:
            type: integer
            description: >-
              How many earlier turns the step that writes the answer is given. Without it, all of them.
              The agent's own memory of the conversation is not cut; a new `threadId` begins without one.
          usePersistentMemory:
            type: boolean
            default: true
            description: Whether the turn is saved to the stored conversation, and begins from what is there.
          fileIds:
            type: array
            items:
              type: string
            description: Files for this turn, by the ids that the upload gave.
          rewindTo:
            type: integer
            description: >-
              For an earlier message that the user has edited. The conversation keeps this many of its
              turns, the later ones are dropped, and `userQuery` is answered after them. Where that
              cannot be done nothing changes, and the `error` has the `reason` `rewind_refused`.
          turnKey:
            type: string
            description: >-
              Lets the turn run to its end without its client. 16 to 64 letters, digits, `-` or `_`, new
              for each turn; the same request sent twice is one turn. For the stream only.
          provider:
            type: string
            description: >-
              Whose model answers, as `GET /agent/models` lists them. Where people sign in, the deployment
              chooses and this is not read. Also read as `llmProvider`.
          model:
            type: string
            description: Which model answers, as with `provider`. Also read as `llmModel`.
          reasoningEffort:
            type: string
            enum: [none, low, medium, high, xhigh]
            description: How long a reasoning model may think. Dropped for a model that has no such setting.
          enabledSearchMethods:
            type: array
            items:
              type: string
              enum: [keyword_search, semantic_search, neo4j_search, neo4j_get_element_by_id,
                     neo4j_explore_related_nodes, spatial_search, opengeodata_search, overpass_search,
                     web_search, web_fetch, agent_kb_search, get_kb_block, kb_method_search,
                     get_method_contract]
            description: >-
              The ways to search the catalogue and the web, if not all of them. The knowledge base's own
              tools and OpenStreetMap's (`overpass_search`) stay either way. An unknown name is refused.
          codeExec:
            type: boolean
            description: >-
              Whether the agent may write and run code in its sandbox. Without it, as the deployment
              says. Only in local and dev mode does `true` turn on what the deployment has off.
          includeMcpTools:
            type: boolean
            description: Whether to offer the tools of this project's MCP server. Without it, as the deployment says.
          mcpModules:
            type: array
            items:
              type: string
            description: Which modules of that server. Without it, `spatial_analysis_tools`.
          skillPaths:
            type: array
            items:
              type: string
            description: Folders on the server to read skills from, in local and dev mode. Also read as `skillRoots`.
          agentLoop:
            type: string
            enum: [single, peers]
            description: >-
              Which agent runs the turn, where the deployment leaves that open. `single` is the default,
              `peers` the older one, which is no longer developed.
          validation:
            type: boolean
            description: >-
              `false` leaves out the model that checks the answer against its sources. The checks that go
              by rules always run. Also read as `validate`.
          chatOnly:
            type: boolean
            description: For a client that shows text alone. The turn then draws no map, and knows that there is none.
          createMode:
            type: boolean
            description: Lets the turn write and test a tool for the user. For signed-in users, not on a chat-only turn.
          agentDev:
            type: boolean
            description: >-
              Whether to send the detailed events (`search`, `analysis`, `agent_trace`). Without it, as
              the deployment says. For the stream only.
      AgentChatResult:
        type: object
        properties:
          answer:
            type: string
            description: The answer, as Markdown.
          message_id:
            type: string
            description: The turn's id in the stored conversation.
          threadId:
            type: string
            description: The conversation. Send it with the next turn.
          memoryId:
            type: string
            description: The stored conversation, null where none is kept.
          fileIds:
            type: array
            items:
              type: string
            description: The files that the request named.
          agent_result:
            type: object
            description: >-
              The run itself. In its `orchestration_result` are the documents that it found (`evidence`)
              and what its tools returned (`analysis_results`).
          opengeodata_results:
            type: array
            items:
              type: object
            description: >-
              The records of public datasets that it found, with `title`, `url`, `provider`, and `bbox`
              where that is known.
          routeTrace:
            type: object
            description: What ran, in short, with `route`, `called_tools` and `analysis_called_tools`.
          availableSkills:
            type: array
            items:
              type: object
            description: The skills that the turn could load, with `name` and `description`.
          skillPaths:
            type: array
            items:
              type: string
            description: As in the request.
          usage:
            type: object
            description: >-
              What the turn's model calls took and cost, in total and by model. For a signed-in user
              also what they have used `today`, with their limits.
          chatOnly:
            type: boolean
            description: True on a chat-only turn.
          validation:
            type: boolean
            description: False when no model checked the answer.
          warning:
            type: string
            description: What went wrong beside the answer, such as a turn that could not be saved.
          elements:
            type: array
            items:
              type: object
            description: >-
              Always empty, as are `count`, `retrievalSteps`, `reactHistory` and `artifacts`. They are
              kept for older clients.
          count:
            type: integer
          retrievalSteps:
            type: array
            items:
              type: object
          reactHistory:
            type: array
            items:
              type: object
          artifacts:
            type: object
    """
    try:
        # Identity first: it can satisfy the credential check on its own, and running the key
        # gate ahead of it refuses a signed-in visitor before anyone asks who they are.
        try:
            _request_user = _require_user()
        except identity.IdentityError as exc:
            return _identity_error_response(exc)

        try:
            _require_agent_chat_api_key(_request_user)
        except PermissionError as exc:
            return jsonify({"error": str(exc)}), 403
        except RuntimeError as exc:
            logger.error("Agent chat stream API key misconfigured: %s", exc)
            return jsonify({"error": "Server misconfiguration: API key not set"}), 500

        data = _chat_request_body()
        normalized = _normalize_agent_chat_request(data)
        user_query = normalized["user_query"]
        if not user_query:
            def _single_error():
                yield _sse_event("error", {"error": "Missing userQuery in request body."})
            return Response(
                stream_with_context(_single_error()),
                mimetype="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
            )

        _limit_refusal = _daily_limit_refusal(_request_user)
        if _limit_refusal:
            # An SSE error event like the missing-query case above, so the chat shows the message
            # in place of an answer instead of a raw HTTP failure.
            def _limit_error():
                yield _sse_event("error", _limit_refusal)
            return Response(
                stream_with_context(_limit_error()),
                mimetype="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
            )
        # A turn that has begun is not a new one: its page lost the connection, and asks for it again.
        if not turn_jobs.begun(data, _request_user) and (paused := pause.refusal()):
            return paused

        logger.info(f"Streaming agent chat: {user_query[:100]}...")
        _stream_chat_only = _request_chat_only(data)
        if _stream_chat_only:
            logger.info("Chat-only turn: no map for this turn")
        _stream_validation = requested_validation(data)
        _stream_loop = single_loop.requested(data)
        _stream_create = create_mode.requested(data)
        if _stream_validation is False:
            logger.info("Validation off for this turn: no model audits the answer")

        def generate():
            error_emitted = False
            stream_session_token = set_file_store_session(normalized.get("thread_id"))
            stream_user_token = identity.set_user(_request_user)
            stream_chat_only_token = set_chat_only(_stream_chat_only)
            stream_validation_token = set_validation(_stream_validation)
            stream_loop_token = single_loop.set_requested(_stream_loop)
            stream_plugin_request_undo = _plugins.registry().bind_request(data)
            stream_create_token = create_mode.set_on(_stream_create)
            try:
                try:
                    _assert_chat_memory_owner(normalized)
                except MemoryAccessDenied:
                    logger.info("Stream refused: memory %s is not this caller's",
                                normalized.get("memory_id") or normalized.get("thread_id"))
                    # Headers are long gone by now, so the refusal travels as an SSE frame
                    # rather than a status code. Same wording as the JSON path.
                    yield _sse_event("error", {"error": "No conversation found for that id.",
                                               "reason": "not_your_conversation"})
                    return
                for item in stream_agent_chat_events(
                    user_input=user_query,
                    thread_id=normalized.get("thread_id"),
                    memory_id=normalized.get("memory_id"),
                    conversation_name=normalized.get("conversation_name"),
                    recent_k=normalized.get("recent_k"),
                    tool_strategy=normalized.get("tool_strategy", "granular"),
                    include_mcp_tools=bool(normalized.get("include_mcp_tools", False)),
                    mcp_modules=_parse_mcp_modules(normalized.get("mcp_modules")),
                    enabled_search_methods=_parse_enabled_search_methods(normalized.get("enabled_search_methods")),
                    use_persistent_memory=bool(normalized.get("use_persistent_memory", True)),
                    smart_tool_routing=bool(normalized.get("smart_tool_routing", True)),
                    forced_intent=normalized.get("forced_intent"),
                    file_ids=normalized.get("file_ids"),
                    skill_roots=normalized.get("skill_roots"),
                    verbose=bool(normalized.get("verbose", False)),
                    agent_dev=normalized.get("agent_dev"),
                    code_exec=normalized.get("code_exec"),
                    unified_peer=normalized.get("unified_peer"),
                    llm_provider=normalized.get("llm_provider"),
                    llm_model=normalized.get("llm_model"),
                    reasoning_effort=normalized.get("reasoning_effort"),
                    rewind_to=normalized.get("rewind_to"),
                ):
                    event_name = str(item.get("event") or "message")
                    payload = item.get("data") or {}
                    agent_role = item.get("agent_role") or payload.get("role")
                    node_name = item.get("node")

                    # Heartbeat during quiet stretches (long LLM/sandbox runs): an SSE COMMENT
                    # line keeps bytes flowing so clients/proxies (e.g. Node fetch's 300s body
                    # timeout) don't kill the stream; SSE parsers ignore comment lines.
                    if event_name == "keepalive":
                        yield ": keepalive\n\n"
                        continue

                    # Graph node lifecycle (triage / fast_answer / orchestrate):
                    # surface distinctly so the UI can show pipeline progress.
                    if event_name in {"node_started", "node_completed"}:
                        yield _sse_event(
                            "node",
                            {
                                "type": event_name,
                                "stage": payload.get("stage") or node_name,
                                "node": node_name or payload.get("stage"),
                                "agent": str(agent_role or payload.get("agent") or ""),
                                "message": payload.get("message"),
                                "detail": payload,
                            },
                        )
                        continue

                    # Categorized events for richer frontend consumption
                    if event_name == "route_trace":
                        yield _sse_event("routing", {"type": "route_trace", "detail": payload})

                    if event_name == "status":
                        stage = payload.get("stage")
                        if stage in {"initialized", "intent_classified", "policy_resolved"}:
                            yield _sse_event("routing", {"type": stage, "detail": payload})

                    if event_name in {"subagent_started", "subagent_completed"}:
                        role = payload.get("role") or agent_role
                        category = _category_for_agent_role(role)
                        yield _sse_event(
                            category,
                            {"type": event_name, "agent": str(role or ""), "node": node_name, "detail": payload},
                        )

                    if event_name in {"tool_call", "tool_result", "tool_error"}:
                        category = _category_for_agent_role(agent_role)
                        display_agent_role = str(agent_role or payload.get("agent") or "")
                        yield _sse_event(
                            category,
                            {"type": event_name, "agent": display_agent_role, "node": node_name, "detail": payload},
                        )
                        trace_agent_role = display_agent_role
                        trace_kind = {
                            "tool_call": "llm_tool_decision",
                            "tool_result": "tool_result",
                            "tool_error": "tool_error",
                        }[event_name]
                        yield _sse_event(
                            "agent_trace",
                            _agent_trace_event(
                                {
                                    **payload,
                                    "kind": trace_kind,
                                    "agent": trace_agent_role,
                                }
                            ),
                        )

                    if event_name in {
                        "llm_interaction",
                        "llm_start",
                        "llm_error",
                        "decision",
                        "mcp_call_start",
                        "mcp_call_end",
                        "mcp_call_error",
                        # The error-and-repair story. Without these three the trace shows a tool
                        # being called twice and never says the first attempt failed, which is
                        # how a 1.6s rejection read as a duplicate tile sweep for two rounds of
                        # diagnosis. tool_dead_end is not new — the supervisor has emitted it
                        # whenever a tool failed twice and it re-ran the peer with an
                        # observation, and it was dropped HERE, so the one repair mechanism the
                        # agent already had has never been visible to anyone watching.
                        "tool_retry",
                        # The model's sentence beside its tool calls: what it is about to do
                        # and why. The map UI shows it above the calls' action lines.
                        "tool_plan",
                        "tool_recovered",
                        "tool_dead_end",
                        # Provider token counts, one per model call (streaming_trace's
                        # UsageCallbackHandler). Detail tier: a cost per turn is a developer's
                        # question, and gis_harness reads it to say what a run cost.
                        "llm_usage",
                    }:
                        yield _sse_event("agent_trace", _agent_trace_event(payload))

                    if event_name in {"turn", "code_progress", "code_review", "cancelled"}:
                        # turn: the id Stop cancels (POST /agent/chat/cancel). code_progress: a
                        # running sandbox's heartbeat. code_review: the concurrent reviewer's
                        # verdict. cancelled: the turn stopped on request. Forwarded as they are.
                        yield _sse_event(event_name, payload)
                        continue

                    if event_name in _plugins.stream_events():
                        # An event a loaded plugin declares (stage 138), forwarded as it is: the
                        # map's `map_layer` (a layer to draw, with its whole geometry) and
                        # `map_action` (a change to layers already there). Additive: a client
                        # that ignores an event it does not know is unaffected.
                        yield _sse_event(event_name, payload)
                        continue

                    if event_name == "question":
                        # The turn ends on a question for the user (agent_runtime/ask_user.py):
                        # its text and options, so a client can draw them as choices. Additive,
                        # as map_layer was: the question is also the turn's answer text, so a
                        # client that ignores this event still shows it.
                        yield _sse_event("question", payload)
                        continue

                    if event_name == "completed":
                        yield _sse_event(
                            "answer",
                            {"type": "completed", "final_answer": payload.get("final_answer"), "detail": payload},
                        )

                    if event_name == "response":
                        yield _sse_event("answer", {"type": "result", "answer": payload.get("answer"), "detail": payload})

                    # Node-compatible events: status / result / error
                    if event_name == "status":
                        stage = payload.get("status") or payload.get("stage")
                        if stage:
                            # `message` is what the map UI shows of a status: that the turn waits.
                            yield _sse_event("status", {"status": _humanize_stage(stage),
                                                        **({"message": payload["message"]} if payload.get("message") else {})})
                        continue

                    if event_name == "memory_loaded":
                        yield _sse_event("status", {"status": "Augmenting question"})
                        continue

                    if event_name == "memory_saved":
                        yield _sse_event("status", {"status": "Updating memory"})
                        continue

                    if event_name == "warning":
                        yield _sse_event("status", {"status": str(payload.get("message") or "Warning")})
                        continue

                    if event_name in {"subagent_started", "subagent_completed"}:
                        role = payload.get("role") or "agent"
                        msg = f"{'Running' if event_name == 'subagent_started' else 'Completed'} {role}"
                        yield _sse_event("status", {"status": msg})
                        continue

                    if event_name == "verification_result":
                        yield _sse_event("status", {"status": "Verification"})
                        continue

                    if event_name == "response":
                        yield _sse_event("result", _format_agent_chat_result(payload))
                        continue

                    if event_name == "error":
                        message = payload.get("error") or payload.get("message") or "Unknown error"
                        diagnostic_text = payload.get("diagnosticText")
                        error_text = str(message)
                        if diagnostic_text:
                            error_text = f"{error_text}\n\n{diagnostic_text}"
                        error_payload = {"error": error_text}
                        if diagnostic_text:
                            error_payload["diagnosticText"] = diagnostic_text
                        if payload.get("diagnostics"):
                            error_payload["diagnostics"] = payload.get("diagnostics")
                            for trace_event in _diagnostic_agent_trace_events(payload.get("diagnostics")):
                                yield _sse_event("agent_trace", trace_event)
                        error_emitted = True
                        yield _sse_event("error", error_payload)
                        continue

            except ValueError as e:
                # A validation error IS actionable as written — it describes the caller's own
                # malformed request — so it is passed through rather than genericised.
                _log_chat_validation(e)
                refused = {"error": str(e), "code": "invalid_request", "retryable": False}
                if getattr(e, "reason", None):
                    # An edit of an earlier message that was not made (stage 183): the client
                    # puts its transcript back, since nothing of the conversation changed.
                    refused.update(reason="rewind_refused", detail=e.reason)
                yield _sse_event("error", refused)
            except Exception as e:
                logger.error(f"Error streaming agent chat: {str(e)}", exc_info=True)
                if error_emitted:
                    return
                error_payload = _classify_stream_error(e)
                diagnostics = getattr(e, "diagnostics", None)
                if diagnostics:
                    error_payload["diagnostics"] = diagnostics
                    diagnostic_text = diagnostics.get("readable_trace") if isinstance(diagnostics, dict) else None
                    if diagnostic_text:
                        error_payload["diagnosticText"] = diagnostic_text
                        error_payload["error"] = f"{error_payload['error']}\n\n{diagnostic_text}"
                    for trace_event in _diagnostic_agent_trace_events(diagnostics):
                        yield _sse_event("agent_trace", trace_event)
                yield _sse_event("error", error_payload)

            finally:
                # A stream that is cancelled mid-flight must not leave this thread bound to
                # the conversation; the next request on it would inherit the scope.
                reset_file_store_session(stream_session_token)
                identity.reset_user(stream_user_token)
                reset_chat_only(stream_chat_only_token)
                reset_validation(stream_validation_token)
                single_loop.reset_requested(stream_loop_token)
                stream_plugin_request_undo()
                create_mode.reset(stream_create_token)

        def answered():
            with pause.answering():
                yield from generate()

        # A turn whose page may leave it and come back runs on its own thread (gateway/turn_jobs.py).
        return turn_jobs.respond(data, _request_user, answered) or Response(
            stream_with_context(answered()),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )
    except ValueError as e:
        _log_chat_validation(e)
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error processing agent chat stream: {str(e)}", exc_info=True)
        return jsonify({"error": f"Internal server error: {str(e)}"}), 500


def _log_chat_validation(exc: ValueError) -> None:
    """A refused rewind (stage 183) is the expected answer to an edit that cannot be made, and is
    logged as information; any other invalid request stays an error (stage 183.1)."""
    if getattr(exc, "reason", None):
        logger.info("Agent chat edit refused (%s): %s", exc.reason, exc)
    else:
        logger.error(f"Agent chat stream validation error: {str(exc)}")


@app.route('/query/batch', methods=['POST'])
@require_api_key
def batch_query():
    """
    Batch query endpoint for processing multiple queries in one call.

    ---
    tags:
      - RAG
      - Query
    consumes:
      - application/json
    produces:
      - application/json
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - queries
          properties:
            queries:
              type: array
              items:
                type: object
                properties:
                  user_input:
                    type: string
                    example: What datasets are available for Chicago crime?
                  memory_id:
                    type: string
                    nullable: true
                  params:
                    type: object
                    nullable: true
                  session_context:
                    type: object
                    nullable: true
    responses:
      200:
        description: Batch query results.
        schema:
          type: object
          properties:
            results:
              type: array
              items:
                type: object
                properties:
                  success:
                    type: boolean
                  answer:
                    type: object
                  evidence:
                    type: object
                  error:
                    type: string
      400:
        description: Validation error.
      500:
        description: Internal server error.
    """
    try:
        data = request.get_json() or {}
        queries = data.get('queries', [])

        if not queries or not isinstance(queries, list):
            return jsonify({"error": "queries must be a non-empty list"}), 400

        results = []
        for query_data in queries:
            try:
                result = run_pipeline(
                    user_input=query_data.get('user_input'),
                    memory_id=query_data.get('memory_id'),
                    params=_pipeline_params(query_data),
                    session_context=query_data.get('session_context', {})
                )
                results.append({
                    "success": True,
                    "answer": result.get("answer", {}),
                    "evidence": result.get("evidence", {})
                })
            except Exception as e:
                results.append({
                    "success": False,
                    "error": str(e)
                })

        return jsonify({"results": results}), 200

    except Exception as e:
        logger.error(f"Error processing batch query: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


if __name__ == '__main__':
    port = int(os.getenv('PORT', 5002))
    debug = os.getenv('DEBUG', 'false').lower() == 'true'
    from agent_runtime import admin_run
    from rag_pipeline.search import agent_kb

    admin_run.take_up_cut_runs()      # deploy/gunicorn.conf.py does both for the image's server
    agent_kb.log_store_state()
    # On this machine only, unless AGENT_HOST says otherwise: in local mode the agent asks nobody for a key.
    app.run(host=os.getenv('AGENT_HOST') or '127.0.0.1', port=port, debug=debug)
