"""What a chat request means: its fields, its limits, and how its stream is written (gateway G3e).

Moved here from ``api/server.py``, unchanged: the request normaliser (camelCase and snake_case,
the demo pin, what a token-mode caller may choose), the persistence switch, the conversation
ownership check for a turn, the daily credit limit refusal, the CORS
origins and the SSE event writer. The gateway's front applies them at the edge, and the agent's
routes import them back.
"""
from __future__ import annotations

import json
import logging
import re
import os
from typing import Any, Optional

from flask import jsonify, request

from agent_runtime import deployment_mode
from agent_runtime.strict_json import strict_dumps
from rag_pipeline.memory_module import MemoryAccessDenied
from rag_pipeline.memory_module import assert_owner as assert_memory_owner

logger = logging.getLogger(__name__)


def _no_wildcard(origins: list) -> list:
    """The list without "*". CORS is sent with credentials (the platform's pages send their
    cookie), and with credentials flask_cors answers a "*" by echoing whatever origin asked, which
    would let any site make signed-in requests. Name each origin instead."""
    kept = [o for o in origins if "*" not in o]
    if len(kept) != len(origins):
        logger.warning("CORS origins may not contain '*' (the API sends credentials); ignoring it.")
    return kept


#: The I-GUIDE platform's own sites: i-guide.io and any subdomain of it (dev., platform., agent.),
#: over HTTPS only. Their pages call the agent with their session cookie or Authorization header
#: (the platform's JWT) and the X-API-KEY header, so they are always allowed, with credentials,
#: whatever the deployment lists. Anchored at both ends, so a lookalike host
#: (i-guide.io.example.com, evil-i-guide.io) or plain http does not match.
PLATFORM_ORIGIN = re.compile(r"^https://([a-z0-9-]+\.)*i-guide\.io$", re.IGNORECASE)


def cors_allowed_origins() -> list:
    """What CORS is installed with: the deployment's listed origins, then the platform's sites."""
    return [*_cors_origins(), PLATFORM_ORIGIN]


def _cors_origins() -> list:
    """Cross-origin allowlist.

    ``AGENT_CORS_ORIGINS`` (comma-separated) wins; otherwise fall back to the
    existing ``ALLOWED_DOMAIN_LIST`` (a JSON array) so deployments already
    carrying that value keep working. Empty means no cross-origin access —
    same-origin callers, including the bundled dashboard, are unaffected.
    """
    raw = str(os.getenv("AGENT_CORS_ORIGINS") or "").strip()
    if raw:
        return _no_wildcard([o.strip() for o in raw.split(",") if o.strip()])

    legacy = str(os.getenv("ALLOWED_DOMAIN_LIST") or "").strip()
    if legacy:
        try:
            parsed = json.loads(legacy)
            if isinstance(parsed, list):
                return _no_wildcard([str(o).strip() for o in parsed if str(o).strip()])
        except ValueError:
            logger.warning("ALLOWED_DOMAIN_LIST is not valid JSON; ignoring it.")

    logger.warning(
        "No AGENT_CORS_ORIGINS (or ALLOWED_DOMAIN_LIST) configured; cross-origin "
        "requests are refused. Set AGENT_CORS_ORIGINS if a browser on another "
        "origin must call this API."
    )
    return []


# --- how large a request may be (stage 391) ------------------------------------------------------

UPLOAD_ENV = "AGENT_UPLOAD_MAX_MB"
#: Anything but an upload of files: a question, a stored conversation, a setting.
OTHER_MAX_MB = 64


def upload_max_mb() -> int:
    """How much one upload may bring, all its files together. 0: no limit."""
    try:
        return max(0, int(os.getenv(UPLOAD_ENV) or 500))
    except ValueError:
        logger.warning("%s is not a whole number; 500 applies", UPLOAD_ENV)
        return 500


def limit_bodies(app: Any) -> None:
    """Refuse a request that is too large before any of it is read. Without this, one request can fill the
    memory or the disk of the process that answers everybody."""
    @app.before_request
    def _limit_body():
        files = (request.mimetype or "") == "multipart/form-data"
        mb = upload_max_mb() if files else OTHER_MAX_MB
        if not mb:
            return None
        # What names no length is counted while it is read.
        request.max_content_length = mb * 1024 * 1024
        if (request.content_length or 0) <= request.max_content_length:
            return None
        what = "These files are" if files else "This request is"
        return jsonify({"error": f"{what} larger than the {mb} MB that can be sent at once."
                                 + (" Send fewer at a time, or a smaller part of the data." if files else ""),
                        "reason": "too_large"}), 413


def _coalesce(*values):
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def _demo_mode() -> bool:
    """True when this deployment is in demo mode — see ``agent_runtime.deployment_mode``.

    Demo turns OFF the API-key check on every agent endpoint and tells the UI to hide its
    connection settings, so a page can be handed to an audience without also handing them a
    credential to paste. That is the whole point of it, and it is also exactly why it is not the
    default: with it on, anyone who finds the URL can run turns that spend this deployment's
    Earth Engine quota and LLM budget. Set it only on a deployment you are willing to have used.

    Kept as a named helper rather than inlined: it is read from a dozen places here, and the
    legacy ``DEMO_MODE=true`` env still selects it when ``AGENT_MODE`` is unset.
    """
    return deployment_mode.is_demo()


# Which model answers in demo mode. Configurable, but with a real default rather than falling
# through to OPENAI_CHAT_MODEL: a demo is handed to an audience, and "whatever this deployment
# happens to be set to" is not a demo decision.
DEMO_MODEL_DEFAULT = "gpt-5.6-luna"


DEMO_PROVIDER_DEFAULT = "openai"


def _demo_model() -> tuple:
    """(provider, model) for demo mode, from DEMO_MODEL / DEMO_MODEL_PROVIDER."""
    return (str(os.getenv("DEMO_MODEL_PROVIDER") or DEMO_PROVIDER_DEFAULT).strip(),
            str(os.getenv("DEMO_MODEL") or DEMO_MODEL_DEFAULT).strip())


def _client_may_choose_the_model() -> bool:
    """Whether a model named by the request is honoured, or dropped for the deployment's own.

    The only control that can change the model is the settings panel, and BOTH demo and token
    mode hide it — demo because there is nothing to configure, token because the credential is a
    cookie rather than something you paste. A value left in a returning visitor's localStorage
    then pins them to a model they can neither see nor change.

    That is not hypothetical. Token mode was switched on while browsers still held
    `gpt-oss:120b`; the deployment default moved to gpt-5.6-luna and every request from the map
    UI kept asking for the old one, with no picker to correct it. Demo mode already had this
    guard for exactly this reason; token mode hid the same panel without it.
    """
    return not (_demo_mode() or deployment_mode.is_token())


PERSISTENT_MEMORY_ENV = "AGENT_PERSISTENT_MEMORY"


def _persistent_memory_allowed() -> bool:
    """Whether this server may write conversations to the conversation store at all.

    The request's ``usePersistentMemory`` was the only switch, and the map UI always sends true.
    So a server run against a deployment-shaped ``.env``, which names the production cluster,
    wrote every test turn into production's chat_memory and chat_traces. ``AGENT_PERSISTENT_MEMORY=0``
    keeps conversations in-process for every request (session memory still carries context
    within a conversation). Unset honours the request, exactly as before.
    """
    return (os.getenv(PERSISTENT_MEMORY_ENV) or "").strip().lower() not in {"0", "false", "no", "off"}


def _assert_chat_memory_owner(normalized: dict) -> None:
    """Refuse a turn on a conversation that is not the caller's, or that was deleted.

    The service keys the turn's memory on ``memory_id or thread_id``, so the edge checks THAT,
    not ``memory_id`` alone. Checking only ``memory_id`` let a turn that named another user's
    conversation as its ``threadId`` read that conversation's history into its own context and
    append its turn to it, in strict mode too (measured in S9.14). A ``threadId``-only turn is
    also how every first turn starts, so there a missing document passes: the turn creates it.
    """
    if normalized.get("memory_id"):
        assert_memory_owner(normalized["memory_id"])
    elif normalized.get("thread_id") and normalized.get("use_persistent_memory"):
        try:
            assert_memory_owner(normalized["thread_id"], allow_missing=True)
        except MemoryAccessDenied:
            raise
        except Exception as exc:  # noqa: BLE001
            # The store could not be read. Before this check existed, such a first turn read the
            # store only inside the service, failed there, and fell back to in-process memory;
            # refusing it now would turn a store outage into failed first turns. So the turn runs
            # with that fallback on purpose: persistence off, which also means the service never
            # makes the read this check could not, so a store that recovers mid-turn cannot let it
            # through unchecked.
            logger.warning("Chat ownership check for thread %s could not read the store (%s); "
                           "running the turn without persistent memory",
                           normalized["thread_id"], exc)
            normalized["use_persistent_memory"] = False


def _chat_request_body() -> dict:
    """The chat request as it was sent. Anything but a JSON object is the caller's mistake: a ``ValueError``."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError("The request's body must be a JSON object, sent as application/json")
    return data


def _normalize_agent_chat_request(data: dict) -> dict:
    """Normalize camelCase frontend fields to internal snake_case, accepting both."""
    if _coalesce(data.get("filePaths"), data.get("file_paths")):
        # No tool opens a path since stage 372, so a turn given some sent the model looking for them.
        raise ValueError("filePaths is no longer read. Upload the files to /agent/files/upload, and send "
                         "their ids in fileIds")
    user_query = _coalesce(data.get("userQuery"), data.get("user_input"))
    memory_id = _coalesce(data.get("memoryId"), data.get("memory_id"))
    thread_id = _coalesce(data.get("threadId"), data.get("thread_id"))
    conversation_name = _coalesce(data.get("conversationName"), data.get("conversation_name"))
    recent_k = _coalesce(data.get("recentK"), data.get("recent_k"))
    tool_strategy = _coalesce(data.get("toolStrategy"), data.get("tool_strategy"), "granular")
    # include_mcp_tools is tri-state: absent (None) falls back to the AGENT_INCLUDE_MCP_TOOLS
    # env default (ON), so the analyze peer's MCP tools (spatial/data) are available by default.
    from agent_runtime.langchain_mcp_tools import mcp_tools_enabled
    _mcp_raw = _coalesce(data.get("includeMcpTools"), data.get("include_mcp_tools"))
    include_mcp_tools = mcp_tools_enabled() if _mcp_raw is None else bool(_mcp_raw)
    mcp_modules = _coalesce(data.get("mcpModules"), data.get("mcp_modules"))
    enabled_search_methods = _coalesce(data.get("enabledSearchMethods"), data.get("enabled_search_methods"))
    # Local mode overrides the REQUEST: the map UI hard-codes usePersistentMemory=true, so a flag
    # the client controls cannot be the thing that keeps a laptop off a shared store.
    # AGENT_PERSISTENT_MEMORY=0 (the extraction work's switch, M8.66) does the same for one
    # server without changing its mode; either one is enough to keep the store untouched.
    use_persistent_memory = (
        bool(_coalesce(data.get("usePersistentMemory"), data.get("use_persistent_memory"), True))
        and deployment_mode.persistent_memory_allowed()
        and _persistent_memory_allowed())
    smart_tool_routing = bool(_coalesce(data.get("smartToolRouting"), data.get("smart_tool_routing"), True))
    forced_intent = _coalesce(data.get("forcedIntent"), data.get("forced_intent"))
    file_ids = _coalesce(data.get("fileIds"), data.get("file_ids"))
    skill_roots = _coalesce(data.get("skillPaths"), data.get("skill_paths"), data.get("skillRoots"), data.get("skill_roots"))
    verbose = bool(_coalesce(data.get("verbose"), False))
    # agent_dev is tri-state: present (True/False) overrides per request, absent
    # (None) falls back to the AGENT_DEV env var in the streaming layer.
    agent_dev_raw = _coalesce(data.get("agentDev"), data.get("agent_dev"))
    agent_dev = None if agent_dev_raw is None else bool(agent_dev_raw)
    # code_exec is tri-state: absent (None) falls back to the AGENT_CODE_EXEC env
    # default (ON; set AGENT_CODE_EXEC=0/false to disable). Controls the sandboxed
    # execute_code tool for this request.
    code_exec_raw = _coalesce(data.get("codeExec"), data.get("code_exec"))
    # Per-request model selection. Absent BOTH, the agent uses its configured default —
    # OpenAI gpt-4o in this deployment — so an old client behaves exactly as before.
    llm_provider = _coalesce(data.get("llmProvider"), data.get("provider"), data.get("llm_provider"))
    llm_model = _coalesce(data.get("llmModel"), data.get("model"), data.get("llm_model"))
    # Only meaningful for the gpt-5.x / o-series reasoning models; build_llm drops it for
    # models that would reject the argument.
    reasoning_effort = _coalesce(data.get("reasoningEffort"), data.get("reasoning_effort"))
    code_exec = None if code_exec_raw is None else bool(code_exec_raw)
    # A request may narrow what this deployment offers, never widen it, unless the caller is the
    # team (deployment_mode.request_may_widen). Dropped here, at the edge, so nothing downstream
    # has to remember the rule.
    if not deployment_mode.request_may_widen():
        if skill_roots:
            logger.info("request-supplied skill roots ignored in %s mode", deployment_mode.current_mode())
            skill_roots = None
        if code_exec is True:
            from agent_runtime.code_execution import is_code_exec_enabled
            if not is_code_exec_enabled():
                logger.info("codeExec=true ignored: code execution is off for this deployment")
                code_exec = None
    # codePeer / codePeerModel selected an agentic CLI as the code peer until stage 171. The CLIs
    # are detached (experiments/cli_peers/), so a client that still sends them is ignored.
    # Per-request A/B of the orchestration shape. Without this the two architectures could
    # only be compared by restarting the deployment between arms.
    unified_peer = _coalesce(data.get("unifiedPeer"), data.get("unified_peer"))
    # Keep the conversation's first N turns before this one runs: the user edited an earlier
    # message (stage 183). A malformed value is the caller's error, refused here.
    from agent_runtime.rewind import parse as _parse_rewind
    rewind_to = _parse_rewind(_coalesce(data.get("rewindTo"), data.get("rewind_to")))

    return {
        "user_query": str(user_query).strip() if user_query is not None else "",
        "memory_id": str(memory_id).strip() if memory_id is not None else None,
        "thread_id": str(thread_id).strip() if thread_id is not None else None,
        "conversation_name": str(conversation_name).strip() if conversation_name is not None else None,
        "recent_k": recent_k,
        "tool_strategy": str(tool_strategy).strip(),
        "include_mcp_tools": include_mcp_tools,
        "mcp_modules": mcp_modules,
        "enabled_search_methods": enabled_search_methods,
        "use_persistent_memory": use_persistent_memory,
        "smart_tool_routing": smart_tool_routing,
        "forced_intent": forced_intent,
        "file_ids": file_ids,
        "skill_roots": skill_roots,
        "verbose": verbose,
        "agent_dev": agent_dev,
        "code_exec": code_exec,
        "unified_peer": (str(unified_peer).strip().lower() in {"1", "true", "yes", "on"}
                         if unified_peer is not None else None),
        # FORCED in demo mode and DROPPED in token mode, neither of them merely defaulted. The
        # control that would let anyone change the model is the settings panel, and both modes
        # hide it — so a value left in a returning visitor's localStorage would pin them to a
        # model they can neither see nor change. That is the same trap the spatial-tools toggle
        # had. In demo it also bounds what an unauthenticated endpoint can be made to spend.
        #
        # The two differ in what replaces the client's choice. Demo names its own model, because
        # "whatever this deployment happens to be set to" is not a demo decision. Token mode
        # passes None, which means the agent uses its configured default — so changing the
        # deployment's model actually changes what signed-in users get.
        "llm_provider": _demo_model()[0] if _demo_mode() else (
            (str(llm_provider).strip() or None)
            if (llm_provider and _client_may_choose_the_model()) else None),
        "llm_model": _demo_model()[1] if _demo_mode() else (
            (str(llm_model).strip() or None)
            if (llm_model and _client_may_choose_the_model()) else None),
        "reasoning_effort": (str(reasoning_effort).strip() or None) if reasoning_effort else None,
        "rewind_to": rewind_to,
    }


def _daily_limit_refusal(user: Any) -> Optional[dict]:
    """The refusal for a signed-in user who has spent today's limit, or None.

    One daily budget in credits, Lumen coins plus OpenAI dollars (agent_runtime/usage_limit.py).
    A caller identified by nobody (the service key, dev and local modes) is never limited."""
    owner = getattr(user, "id", None) if user is not None else None
    if not owner:
        return None
    try:
        from agent_runtime import usage_limit

        refusal = usage_limit.refusal(owner)
    except Exception:  # noqa: BLE001 - a broken ledger must not lock everyone out
        logger.warning("daily usage check failed; letting the turn run", exc_info=True)
        return None
    if refusal:
        logger.info("Chat refused: daily usage limit reached (%s)", refusal["spent"])
    return refusal


def _parse_mcp_modules(value):
    if value is None:
        return None
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    raise ValueError("mcp_modules must be a list of strings or a comma-separated string")


def _parse_enabled_search_methods(value):
    """Validate + normalize the retrieval allowlist (unknown name -> ValueError -> HTTP 400).

    An unrecognized method used to be dropped silently, leaving the agent with no retrieval tools
    and an unexplained "no evidence" answer; see agent_runtime.search_methods.
    """
    from agent_runtime.search_methods import normalize_search_methods

    return normalize_search_methods(value)


def _sse_event(name, data):
    # Strict: a `map_layer` event can carry its GeoJSON inline, and a bare NaN in it made the
    # client's JSON.parse of the whole event fail, so the layer arrived with no data at all.
    payload = strict_dumps(data or {}, ensure_ascii=True, default=str)
    return f"event: {name}\ndata: {payload}\n\n"


__all__ = ["DEMO_MODEL_DEFAULT", "DEMO_PROVIDER_DEFAULT", "PERSISTENT_MEMORY_ENV",
           "_assert_chat_memory_owner", "_client_may_choose_the_model", "_coalesce",
           "_cors_origins", "cors_allowed_origins", "_daily_limit_refusal", "_demo_mode", "_demo_model",
           "_chat_request_body", "_normalize_agent_chat_request", "_parse_enabled_search_methods", "_parse_mcp_modules",
           "_persistent_memory_allowed", "_sse_event"]
