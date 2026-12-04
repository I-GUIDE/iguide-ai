from __future__ import annotations

import os
import logging
from pathlib import Path
from typing import Any, Dict, Generator, List, Mapping, Optional, Sequence
from uuid import uuid4

from . import identity, pushed_memory, rewind, thread_scope
from .file_store import get_file_record
from .graph_runtime import run_agent_query, stream_agent_query_events
from .runtime_utils import sanitize_answer_links
from .session_memory import (
    append_session_files,
    append_session_turn,
    build_session_memory_doc,
    get_session_files,
)
from rag_pipeline.memory_module import (create_memory, get_or_create_memory, save_turn_trace,
                                        update_memory)

logger = logging.getLogger(__name__)


def _coerce_recent_history(chat_history: Sequence[Mapping[str, Any]], recent_k: Optional[int]) -> Sequence[Mapping[str, Any]]:
    if recent_k is None:
        return chat_history
    if recent_k <= 0:
        return []
    return chat_history[-recent_k:]


def _build_chat_history(memory_doc: Optional[Mapping[str, Any]], recent_k: Optional[int] = None) -> List[Dict[str, str]]:
    history = (memory_doc or {}).get("chat_history") or []
    selected = _coerce_recent_history(history, recent_k)
    messages: List[Dict[str, str]] = []
    for entry in selected:
        user_query = str(entry.get("userQuery") or "").strip()
        answer = str(entry.get("answer") or "").strip()
        if user_query:
            messages.append({"role": "user", "content": user_query})
        if answer:
            messages.append({"role": "assistant", "content": answer})
    return messages


def _extract_agent_answer(result: Mapping[str, Any]) -> str:
    final_answer = result.get("final_answer")
    if isinstance(final_answer, str) and final_answer.strip():
        return final_answer.strip()

    analysis_result = result.get("analysis_result")
    if isinstance(analysis_result, Mapping):
        messages = analysis_result.get("messages")
        if isinstance(messages, list):
            for message in reversed(messages):
                if isinstance(message, Mapping):
                    content = message.get("content")
                    if isinstance(content, str) and content.strip():
                        return content.strip()
                content = getattr(message, "content", None)
                if isinstance(content, str) and content.strip():
                    return content.strip()
    return ""


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]

    content = getattr(value, "content", None)
    if content is not None:
        payload: Dict[str, Any] = {
            "type": value.__class__.__name__,
            "content": _json_safe(content),
        }
        name = getattr(value, "name", None)
        if name:
            payload["name"] = str(name)
        tool_call_id = getattr(value, "tool_call_id", None)
        if tool_call_id:
            payload["tool_call_id"] = str(tool_call_id)
        tool_calls = getattr(value, "tool_calls", None)
        if tool_calls:
            payload["tool_calls"] = _json_safe(tool_calls)
        return payload

    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return _json_safe(model_dump())
        except Exception:
            pass

    return str(value)


def _extract_opengeodata_results(agent_result: Optional[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Project the OpenGeoData hits out of the run's evidence so the client receives them as
    structured JSON objects (title, url, source, provider, bbox, links, ...) alongside the
    markdown answer. Returns [] when the run used no OpenGeoData (or a non-supervisor path).

    Never raises: this runs while building the terminal streaming response, so any failure here
    must degrade to [] rather than abort the stream (which would deprive the client of its
    result event).
    """
    try:
        if not isinstance(agent_result, Mapping):
            return []
        orch = agent_result.get("orchestration_result")
        evidence = orch.get("evidence") if isinstance(orch, Mapping) else None
        results: List[Dict[str, Any]] = []
        for doc in (evidence or []):
            if not isinstance(doc, Mapping):
                continue
            src = doc.get("document") if isinstance(doc.get("document"), Mapping) else doc
            etype = str(src.get("element_type") or src.get("resource-type") or "").strip().lower()
            srcname = str(src.get("source") or src.get("source_system") or "").strip().lower()
            if etype == "opengeodata" or srcname == "opengeodata":
                results.append(_json_safe(dict(src)))
        return results
    except Exception as exc:  # pragma: no cover - defensive; must not break the response
        logger.warning("Failed to extract opengeodata_results: %s", exc)
        return []


def _normalize_file_paths(file_paths: Optional[Sequence[Any]]) -> List[str]:
    if isinstance(file_paths, (str, bytes)):
        file_paths = [file_paths]
    normalized: List[str] = []
    for value in file_paths or []:
        text = str(value or "").strip()
        if not text:
            continue
        try:
            normalized.append(str(Path(text).expanduser()))
        except Exception:
            normalized.append(text)
    return normalized


def _augment_user_input_with_files(user_input: str, file_paths: Sequence[str]) -> str:
    if not file_paths:
        return user_input
    attachment_lines = "\n".join(f"- {path}" for path in file_paths)
    return (
        f"{user_input}\n\n"
        "Attached files are available to the agent via local file tools. "
        "Use the provided paths if file inspection is needed:\n"
        f"{attachment_lines}"
    )


def _normalize_file_ids(file_ids: Optional[Sequence[Any]]) -> List[str]:
    if isinstance(file_ids, (str, bytes)):
        file_ids = [file_ids]
    normalized: List[str] = []
    for value in file_ids or []:
        text = str(value or "").strip()
        if text:
            normalized.append(text)
    return normalized


def _augment_user_input_with_file_ids(user_input: str, file_ids: Sequence[str]) -> str:
    if not file_ids:
        return user_input

    lines: List[str] = []
    for file_id in file_ids:
        record = get_file_record(file_id)
        if record:
            lines.append(f"- {file_id} ({record.get('filename', 'unknown')})")
        else:
            lines.append(f"- {file_id}")
    attachment_lines = "\n".join(lines)
    return (
        f"{user_input}\n\n"
        "Uploaded files are available to the agent via local file tools. "
        "Use the exact uploaded file ids, not the display filenames, when inspecting files. "
        "To read an uploaded file inside `execute_code`, pass its file_id(s) in the "
        "`input_files` argument; the file is then available in the working directory under "
        "both its file_id and its original filename. "
        "Use `write_output_file` for downloadable outputs:\n"
        f"{attachment_lines}"
    )


def _normalize_enabled_search_methods(enabled_search_methods: Optional[Sequence[Any]]) -> Optional[List[str]]:
    """Canonical retrieval allowlist, or None for 'all methods'.

    Shares agent_runtime.search_methods with the API layer so a name is validated the same way on
    every entry point; an unknown name raises ValueError rather than silently disabling retrieval.
    """
    from agent_runtime.client_profile import chat_only_search_methods
    from agent_runtime.search_methods import normalize_search_methods

    # A chat-only client (the platform) searches only what it can show (client_profile).
    return chat_only_search_methods(normalize_search_methods(enabled_search_methods))




def _normalize_skill_roots(skill_roots: Optional[Sequence[Any]]) -> Optional[List[str]]:
    if skill_roots is None:
        return None
    if isinstance(skill_roots, (str, bytes)):
        skill_roots = [item.strip() for item in str(skill_roots).split(",")]
    normalized: List[str] = []
    for value in skill_roots or []:
        text = str(value or "").strip()
        if not text:
            continue
        try:
            normalized.append(str(Path(text).expanduser()))
        except Exception:
            normalized.append(text)
    return normalized



def _llm_for_request(provider: Optional[str], model: Optional[str],
                     reasoning_effort: Optional[str] = None) -> Optional[Any]:
    """A per-request model, or None to let the graph use the process default.

    Absent both, the default is whatever build_default_llm resolves — OpenAI gpt-4o in this
    deployment. A bad provider/model is raised here, at the edge, rather than surfacing as an
    opaque 404 from the provider mid-turn.
    """
    if not provider and not model and not reasoning_effort:
        return None
    from agent_runtime.executor_factory import build_llm, supports_reasoning_effort

    llm = build_llm(provider=provider, model=model, reasoning_effort=reasoning_effort)
    # Log what was actually resolved. Which model answered is otherwise invisible: the
    # transport log shows only the host, and a dropped reasoning_effort looks identical to an
    # applied one.
    logger.info("per-request LLM: provider=%s model=%s reasoning_effort=%s%s",
                provider or "(inferred)", getattr(llm, "model_name", model), reasoning_effort or "-",
                "" if (not reasoning_effort or supports_reasoning_effort(
                    getattr(llm, "model_name", model))) else " (dropped: model does not accept it)")
    return llm


def _thread_ids(thread_id: Optional[str], memory_id: Optional[str]) -> tuple:
    """``(client id, agent key)`` for this turn's conversation.

    The client id is what the client sent and gets back. The agent key is what every piece of
    per-conversation agent state is stored under: the client id scoped to the caller
    (thread_scope, S9.15), so another user's ``threadId`` names none of it. A signed-in turn with
    no id gets one here rather than from the graph, which would otherwise generate an UNSCOPED
    one and hand it back for the next turn to scope differently.
    """
    client = thread_id or memory_id
    if not client and identity.current_user_id():
        client = f"auto-thread-{uuid4()}"
    return client, thread_scope.scoped(client)


def _for_client(event: Dict[str, Any], agent_key: Optional[str],
                client: Optional[str]) -> Dict[str, Any]:
    """The event with the agent key replaced by the client's id.

    The map UI adopts a ``thread_id`` from ANY event as the conversation's id
    (agentClient.ts), so one scoped key reaching it would be sent back as the next turn's
    ``threadId`` and scoped a second time. graph_runtime reports the key it was given in
    ``data.thread_id`` of its status and completed events; nothing else carries one.
    """
    data = event.get("data")
    if agent_key != client and isinstance(data, Mapping) and data.get("thread_id") == agent_key:
        return {**event, "data": {**data, "thread_id": client}}
    return event


def _run_turn(
    *,
    user_input: str,
    thread_id: Optional[str] = None,
    memory_id: Optional[str] = None,
    conversation_name: Optional[str] = None,
    recent_k: Optional[int] = None,
    tool_strategy: str = "granular",
    include_mcp_tools: bool = False,
    mcp_modules: Optional[List[str]] = None,
    enabled_search_methods: Optional[Sequence[Any]] = None,
    use_persistent_memory: bool = True,
    smart_tool_routing: bool = True,
    forced_intent: Optional[str] = None,
    file_paths: Optional[Sequence[Any]] = None,
    file_ids: Optional[Sequence[Any]] = None,
    skill_roots: Optional[Sequence[Any]] = None,
    verbose: bool = False,
    code_exec: Optional[bool] = None,
    unified_peer: Optional[bool] = None,
    llm_provider: Optional[str] = None,
    llm_model: Optional[str] = None,
    reasoning_effort: Optional[str] = None,
) -> Dict[str, Any]:
    effective_thread_id, agent_thread_id = _thread_ids(thread_id, memory_id)
    effective_memory_id = memory_id or thread_id
    memory_doc: Optional[Mapping[str, Any]] = None
    memory_warning: Optional[str] = None
    normalized_file_paths = _normalize_file_paths(file_paths)
    normalized_file_ids = _normalize_file_ids(file_ids)
    normalized_enabled_search_methods = _normalize_enabled_search_methods(enabled_search_methods)
    normalized_skill_roots = _normalize_skill_roots(skill_roots)

    if use_persistent_memory:
        try:
            if effective_memory_id:
                memory_doc = get_or_create_memory(effective_memory_id)
            else:
                effective_memory_id = create_memory(conversation_name or "agent-chat")
                memory_doc = get_or_create_memory(effective_memory_id)
        except Exception as exc:
            logger.warning("Persistent agent chat memory unavailable: %s", exc)
            memory_warning = f"persistent_memory_unavailable: {exc}"
            effective_memory_id = memory_id
            # Fall back to session-local memory so the turn is not memoryless.
            memory_doc = build_session_memory_doc(agent_thread_id)
    else:
        effective_memory_id = None
        # Persistent memory is off, but conversation context must still be
        # preserved locally within the session (keyed by thread_id).
        memory_doc = build_session_memory_doc(agent_thread_id)

    rewind.record_mark(agent_thread_id, len((memory_doc or {}).get("chat_history") or []))
    # Files attached on ANY earlier turn of this session stay accessible: union the
    # session's tracked file_ids with this turn's, so "visualize it" / "execute it"
    # still reach an upload from a previous turn.
    effective_file_ids = list(dict.fromkeys([*get_session_files(agent_thread_id), *normalized_file_ids]))

    chat_history = _build_chat_history(memory_doc, recent_k=recent_k)
    effective_input = _augment_user_input_with_files(user_input, normalized_file_paths)
    effective_input = _augment_user_input_with_file_ids(effective_input, effective_file_ids)

    result = run_agent_query(
        effective_input,
        llm=_llm_for_request(llm_provider, llm_model, reasoning_effort),
        chat_history=chat_history,
        verbose=verbose,
        return_intermediate_steps=True,
        tool_strategy=tool_strategy,
        include_mcp_tools=include_mcp_tools,
        mcp_modules=mcp_modules,
        enabled_search_methods=normalized_enabled_search_methods,
        smart_tool_routing=smart_tool_routing,
        forced_intent=forced_intent,
        thread_id=agent_thread_id,
        skill_roots=normalized_skill_roots,
        code_exec=code_exec,
        unified_peer=unified_peer,
        input_file_ids=effective_file_ids,
    )

    answer = sanitize_answer_links(_extract_agent_answer(result))
    # What the turn's model calls cost (model_pricing.summarize): returned with the answer and
    # kept on the conversation's history entry.
    turn_cost = _charge_turn(result.get("usage") if isinstance(result, Mapping) else None)
    message_id = str(uuid4())
    # The graph reports the key it ran under, or one it generated when it was given none.
    agent_thread_id = result.get("thread_id") or agent_thread_id
    effective_thread_id = effective_thread_id or agent_thread_id
    # Track this turn's uploads in the session so later turns can still use them.
    append_session_files(agent_thread_id, normalized_file_ids)
    persisted_to_opensearch = False
    if use_persistent_memory and effective_memory_id:
        try:
            update_memory(
                effective_memory_id,
                user_query=user_input,
                message_id=message_id,
                answer=answer,
                elements=[],
                usage=turn_cost,
            )
            persisted_to_opensearch = True
        except Exception as exc:
            logger.warning("Failed to persist agent chat turn for %s: %s", effective_memory_id, exc)
            if memory_warning is None:
                memory_warning = f"persistent_memory_update_failed: {exc}"

    # Always record the turn in session-local memory unless it was already
    # durably persisted to OpenSearch, so follow-up turns keep their context
    # within the process even when persistent memory is off (or unavailable).
    if not persisted_to_opensearch:
        append_session_turn(agent_thread_id, user_input, answer)

    response: Dict[str, Any] = {
        "answer": answer,
        "message_id": message_id,
        "memory_id": effective_memory_id,
        "thread_id": effective_thread_id,
        "file_paths": normalized_file_paths,
        "file_ids": normalized_file_ids,
        "skill_roots": normalized_skill_roots,
        "available_skills": result.get("available_skills") or [],
        "enabled_search_methods": normalized_enabled_search_methods,
        "use_persistent_memory": use_persistent_memory,
        "route_trace": result.get("route_trace") or {},
        "opengeodata_results": _extract_opengeodata_results(result),
        "agent_result": _json_safe(result),
    }
    if turn_cost:
        response["usage"] = turn_cost
    if memory_warning:
        response["warning"] = memory_warning
    return response



def _charge_turn(turn_cost: Optional[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    """Add the turn's cost to the signed-in user's day (usage_limit) and return the turn's usage
    with today's totals beside it, so a client can show how much of the day is left."""
    if not turn_cost:
        return turn_cost
    try:
        from agent_runtime import identity, model_pricing, usage_limit

        owner = identity.current_user_id()
        # The calls the model proxy carried were charged as they passed (gateway G1); the turn
        # adds only what bypassed it, and counts itself as a turn. With the proxy off, the
        # unmetered part is the whole cost, as before.
        totals = usage_limit.record(owner, model_pricing.unmetered(turn_cost))
        if totals is None:
            return turn_cost
        return {**turn_cost, "today": {**totals, "limits": usage_limit.limits_for(owner),
                                       "resets_at": usage_limit.resets_at()}}
    except Exception:  # noqa: BLE001 - accounting must never cost the turn
        logger.warning("could not charge the turn's usage", exc_info=True)
        return turn_cost

def _guard_stream(source):
    """Yield from *source*, then yield the exception instead of propagating it.

    A generator that raises unwinds its consumer's `for` loop, so everything after the loop is
    skipped — which is where this module records the turn. Handing the exception back as a value
    lets the recording run first; the caller re-raises once it has.
    """
    try:
        for item in source:
            yield item
    except BaseException as exc:                       # noqa: BLE001 - deliberately total
        if isinstance(exc, (KeyboardInterrupt, SystemExit, GeneratorExit)):
            raise
        yield exc


def _trace_event_cap() -> int:
    """How many raw events one turn may record, from ``AGENT_TRACE_MAX_EVENTS``.

    A separate limit from the store's byte cap and earlier in the pipeline: this one stops an
    unbounded list growing in memory during a runaway turn, which is a problem well before the
    bytes would be.
    """
    raw = str(os.getenv("AGENT_TRACE_MAX_EVENTS") or "").strip()
    try:
        return max(1, int(raw)) if raw else 4000
    except ValueError:
        return 4000


def _stream_turn(
    *,
    user_input: str,
    thread_id: Optional[str] = None,
    memory_id: Optional[str] = None,
    conversation_name: Optional[str] = None,
    recent_k: Optional[int] = None,
    tool_strategy: str = "granular",
    include_mcp_tools: bool = False,
    mcp_modules: Optional[List[str]] = None,
    enabled_search_methods: Optional[Sequence[Any]] = None,
    use_persistent_memory: bool = True,
    smart_tool_routing: bool = True,
    forced_intent: Optional[str] = None,
    file_paths: Optional[Sequence[Any]] = None,
    file_ids: Optional[Sequence[Any]] = None,
    skill_roots: Optional[Sequence[Any]] = None,
    verbose: bool = False,
    agent_dev: Optional[bool] = None,
    code_exec: Optional[bool] = None,
    unified_peer: Optional[bool] = None,
    llm_provider: Optional[str] = None,
    llm_model: Optional[str] = None,
    reasoning_effort: Optional[str] = None,
) -> Generator[Dict[str, Any], None, None]:
    effective_thread_id, agent_thread_id = _thread_ids(thread_id, memory_id)
    effective_memory_id = memory_id or thread_id
    memory_doc: Optional[Mapping[str, Any]] = None
    memory_warning: Optional[str] = None
    normalized_file_paths = _normalize_file_paths(file_paths)
    normalized_file_ids = _normalize_file_ids(file_ids)
    normalized_enabled_search_methods = _normalize_enabled_search_methods(enabled_search_methods)
    normalized_skill_roots = _normalize_skill_roots(skill_roots)

    yield {
        "event": "status",
        "data": {
            "stage": "agent_chat_started",
            "memory_id": effective_memory_id,
            "thread_id": effective_thread_id,
            "file_paths": normalized_file_paths,
            "file_ids": normalized_file_ids,
            "skill_roots": normalized_skill_roots,
            "enabled_search_methods": normalized_enabled_search_methods,
            "use_persistent_memory": use_persistent_memory,
        },
    }

    # The gateway's copy of the conversation, when it answers storage (G3b); else None and the
    # store is read and written here, as before.
    pushed = pushed_memory.current() if use_persistent_memory else None
    if use_persistent_memory:
        try:
            if pushed is not None:
                if pushed.load_error:
                    raise RuntimeError(pushed.load_error)
                effective_memory_id = pushed.memory_id
                memory_doc = {"chat_history": list(pushed.history)}
            elif effective_memory_id:
                memory_doc = get_or_create_memory(effective_memory_id)
            else:
                effective_memory_id = create_memory(conversation_name or "agent-chat")
                memory_doc = get_or_create_memory(effective_memory_id)
            yield {
                "event": "memory_loaded",
                "data": {
                    "memory_id": effective_memory_id,
                    "recent_k": recent_k,
                    "history_length": len((memory_doc or {}).get("chat_history") or []),
                },
            }
        except Exception as exc:
            logger.warning("Persistent agent chat memory unavailable: %s", exc)
            memory_warning = f"persistent_memory_unavailable: {exc}"
            effective_memory_id = memory_id
            # Fall back to session-local memory so the turn is not memoryless.
            memory_doc = build_session_memory_doc(agent_thread_id)
            yield {
                "event": "warning",
                "data": {
                    "stage": "memory_load",
                    "message": memory_warning,
                },
            }
    else:
        effective_memory_id = None
        # Persistent memory is off, but conversation context must still be
        # preserved locally within the session (keyed by thread_id).
        memory_doc = build_session_memory_doc(agent_thread_id)
        yield {
            "event": "status",
            "data": {
                "stage": "persistent_memory_disabled",
                "history_length": len((memory_doc or {}).get("chat_history") or []),
            },
        }

    # Where this turn begins, so a later edit of this message can rewind to it (stage 183).
    rewind.record_mark(agent_thread_id, len((memory_doc or {}).get("chat_history") or []))
    # Carry files attached on earlier turns of this session (see run_agent_chat).
    effective_file_ids = list(dict.fromkeys([*get_session_files(agent_thread_id), *normalized_file_ids]))

    chat_history = _build_chat_history(memory_doc, recent_k=recent_k)
    effective_input = _augment_user_input_with_files(user_input, normalized_file_paths)
    effective_input = _augment_user_input_with_file_ids(effective_input, effective_file_ids)
    completed_response: Optional[Dict[str, Any]] = None
    # The durable record of this turn. Collected unfiltered — `agent_dev` decides what the
    # VIEWER sees, and a record that only holds what someone happened to switch on is not a
    # record. Bounded here as well as at the store, because an unbounded list on a runaway turn
    # is a memory problem long before it is a storage one.
    trace_events: List[Dict[str, Any]] = []
    trace_cap = _trace_event_cap()

    def _record(event: Dict[str, Any]) -> None:
        if len(trace_events) < trace_cap:
            trace_events.append(event)

    stream_error: Optional[BaseException] = None
    cancelled: Optional[str] = None
    for event in _guard_stream(stream_agent_query_events(
        effective_input,
        llm=_llm_for_request(llm_provider, llm_model, reasoning_effort),
        chat_history=chat_history,
        verbose=verbose,
        return_intermediate_steps=True,
        tool_strategy=tool_strategy,
        include_mcp_tools=include_mcp_tools,
        mcp_modules=mcp_modules,
        enabled_search_methods=normalized_enabled_search_methods,
        smart_tool_routing=smart_tool_routing,
        forced_intent=forced_intent,
        thread_id=agent_thread_id,
        skill_roots=normalized_skill_roots,
        agent_dev=agent_dev,
        code_exec=code_exec,
        unified_peer=unified_peer,
        input_file_ids=effective_file_ids,
        trace_recorder=_record,
    )):
        if isinstance(event, BaseException):
            # `_guard_stream` hands the exception back instead of letting it unwind, so the
            # recording below still runs. It is re-raised at the very end, after the turn has
            # been persisted, so the caller's error handling is unchanged.
            stream_error = event
            break
        event = _for_client(event, agent_thread_id, effective_thread_id)
        if event.get("event") == "completed" and isinstance(event.get("data"), Mapping):
            completed_response = dict(event["data"])
        if event.get("event") == "cancelled":
            cancelled = str((event.get("data") or {}).get("reason") or "stopped by the user")
        yield event

    answer = sanitize_answer_links(_extract_agent_answer(completed_response or {}))
    # Every model call of the turn, priced (see run_agent_chat). Absent when the turn failed
    # before completing; the calls it did make are still in its trace's llm_usage events.
    turn_cost = _charge_turn((completed_response or {}).get("usage"))
    if cancelled and not answer.strip():
        # Recorded, so the conversation still holds the question and the next turn knows the
        # last one never answered it.
        answer = f"[Stopped before an answer was composed: {cancelled}.]"
    if stream_error is not None and not answer.strip():
        # A failed turn used to be erased: `update_memory` sits after this loop, so an exception
        # skipped it entirely and the user's own question vanished from the conversation. The
        # next turn was then built from a history with a hole in it, and a follow-up like "why?"
        # referred to something no longer there.
        answer = (f"[This request could not be completed: "
                  f"{type(stream_error).__name__}: {stream_error}]"[:400])
    message_id = str(uuid4())
    # Already translated for the client (_for_client), so this is the client id, or the one the
    # graph generated when it was given none (then both ids are that one).
    effective_thread_id = (completed_response or {}).get("thread_id") or effective_thread_id
    agent_thread_id = agent_thread_id or effective_thread_id
    # Track this turn's uploads in the session so later turns can still use them.
    append_session_files(agent_thread_id, normalized_file_ids)

    # Beside the conversation, not inside it: the snapshot has a 5 MB cap and is fetched to
    # render a sidebar. Deliberately unable to fail the turn — save_turn_trace swallows its own
    # errors, because diagnostics are the least important thing happening here.
    if pushed is not None:
        pushed.memory_id = effective_memory_id      # where the gateway writes, as below
    if use_persistent_memory and effective_memory_id and trace_events:
        trace_args = dict(thread_id=effective_thread_id, query=user_input, events=trace_events,
                          answer=answer, model=llm_model, provider=llm_provider, usage=turn_cost)
        if pushed is not None:
            # The gateway writes it (G3b), after the stream; trace_saved is not a client event.
            pushed.trace = trace_args
        else:
            stored = save_turn_trace(effective_memory_id, **trace_args)
            if stored.get("stored"):
                yield {"event": "trace_saved", "data": stored}

    persisted_to_opensearch = False
    if use_persistent_memory and effective_memory_id:
        try:
            memory_args = dict(user_query=user_input, message_id=message_id, answer=answer,
                               elements=[], usage=turn_cost)
            if pushed is not None:
                # Left for the gateway, which writes it when the stream ends. A write that then
                # fails is reported by the gateway as the warning this branch would have sent.
                pushed.memory = memory_args
            else:
                update_memory(effective_memory_id, **memory_args)
            persisted_to_opensearch = True
            yield {
                "event": "memory_saved",
                "data": {
                    "memory_id": effective_memory_id,
                    "message_id": message_id,
                },
            }
        except Exception as exc:
            logger.warning("Failed to persist agent chat turn for %s: %s", effective_memory_id, exc)
            if memory_warning is None:
                memory_warning = f"persistent_memory_update_failed: {exc}"
            yield {
                "event": "warning",
                "data": {
                    "stage": "memory_save",
                    "message": memory_warning,
                },
            }

    # Record the turn in session-local memory unless it was already durably
    # persisted to OpenSearch, so follow-up turns keep their context within the
    # process even when persistent memory is off (or unavailable).
    if not persisted_to_opensearch:
        append_session_turn(agent_thread_id, user_input, answer)
        yield {
            "event": "memory_saved",
            "data": {
                "scope": "session",
                "thread_id": effective_thread_id,
                "message_id": message_id,
            },
        }

    final_response: Dict[str, Any] = {
        "answer": answer,
        "message_id": message_id,
        "memory_id": effective_memory_id,
        "thread_id": (completed_response or {}).get("thread_id") or effective_thread_id,
        "file_paths": normalized_file_paths,
        "file_ids": normalized_file_ids,
        "skill_roots": normalized_skill_roots,
        "available_skills": (completed_response or {}).get("available_skills") or [],
        "enabled_search_methods": normalized_enabled_search_methods,
        "use_persistent_memory": use_persistent_memory,
        "route_trace": (completed_response or {}).get("route_trace") or {},
        "opengeodata_results": _extract_opengeodata_results(completed_response or {}),
        "agent_result": _json_safe(completed_response or {}),
    }
    if turn_cost:
        final_response["usage"] = turn_cost
    if memory_warning:
        final_response["warning"] = memory_warning
    if stream_error is not None:
        # Persisted first, re-raised now. The caller's handling is unchanged — it still sees the
        # original exception with its original traceback — but the turn is no longer erased from
        # history on the way out.
        raise stream_error
    yield {"event": "response", "data": final_response}


def _rewind_first(rewind_to: Optional[int], thread_id: Optional[str], memory_id: Optional[str],
                  use_persistent_memory: bool, others: int, attached: Any = ()) -> None:
    if rewind_to is None:
        return
    from agent_runtime.file_store import current_session

    pushed = pushed_memory.current() if use_persistent_memory else None
    rewind.rewind(thread_scope.scoped(thread_id or memory_id) if (thread_id or memory_id) else None,
                  rewind_to, others_running=others, memory_id=memory_id or thread_id,
                  persistent=use_persistent_memory, pushed=pushed,
                  file_session=current_session(), attached=attached)


def _key(kwargs: Mapping[str, Any]) -> Optional[str]:
    client = kwargs.get("thread_id") or kwargs.get("memory_id")
    return thread_scope.scoped(client) if client else None


def run_agent_chat(*, rewind_to: Optional[int] = None, **kwargs: Any) -> Dict[str, Any]:
    """One turn. ``rewind_to`` keeps the conversation's first that many turns before it runs
    (an edited earlier message, stage 183); a refusal raises ``rewind.RewindRefused``."""
    with rewind.turn_running(_key(kwargs)) as others:
        _rewind_first(rewind_to, kwargs.get("thread_id"), kwargs.get("memory_id"),
                      bool(kwargs.get("use_persistent_memory", True)), others, kwargs.get("file_ids") or ())
        return _run_turn(**kwargs)


def stream_agent_chat_events(*, rewind_to: Optional[int] = None,
                             **kwargs: Any) -> Generator[Dict[str, Any], None, None]:
    """One streamed turn; ``rewind_to`` as in :func:`run_agent_chat`. The turn counts as running
    until the stream ends or its reader goes away."""
    with rewind.turn_running(_key(kwargs)) as others:
        _rewind_first(rewind_to, kwargs.get("thread_id"), kwargs.get("memory_id"),
                      bool(kwargs.get("use_persistent_memory", True)), others, kwargs.get("file_ids") or ())
        yield from _stream_turn(**kwargs)


__all__ = ["run_agent_chat", "stream_agent_chat_events"]
