from __future__ import annotations

import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from math import sqrt
from typing import Any, Dict, List, Mapping, MutableMapping, Optional

from dotenv import load_dotenv
from opensearchpy import NotFoundError, OpenSearch

try:  # pragma: no cover - optional dependency
    from sentence_transformers import SentenceTransformer
except Exception:  # pragma: no cover - optional dependency
    SentenceTransformer = None  # type: ignore[assignment]

from .state import AgentState, ensure_state_shapes
from .trace_mapping import fit_trace_document

load_dotenv()

logger = logging.getLogger(__name__)

MEMORY_INDEX = os.getenv("OPENSEARCH_MEMORY_INDEX", "chat_memory")
# Raw trace events, one document per TURN — beside the conversation, not inside it. Three
# reasons it is its own index rather than another field on `chat_memory`:
#   * a trace belongs to a turn, and a conversation has many;
#   * the conversation document is fetched to render a sidebar, and traces are large;
#   * the questions asked of a trace are searches ("every turn where execute_code failed"),
#     which wants documents of its own rather than nested objects.
TRACE_INDEX = os.getenv("OPENSEARCH_TRACE_INDEX", "chat_traces")
EMBEDDING_MODEL = os.getenv("MEMORY_EMBEDDER_MODEL", "all-MiniLM-L6-v2")
DEFAULT_STATE_PARAMS: Dict[str, Any] = {"top_k": 8, "max_context_tokens": 6000}

_OPENSEARCH_CLIENT: Optional[OpenSearch] = None
_EMBEDDER: Optional[Any] = None

_PRONOUN_PATTERN = re.compile(r"\b(it|they|them|those|these|that|this|ones?|he|she|we|you)\b", re.IGNORECASE)
REFERENCE_PREFIXES = (
    "and ",
    "also ",
    "what about ",
    "what else ",
    "any other ",
    "how about ",
    "more about ",
    "any ",
    "another ",
    "similarly ",
    "in addition ",
    "like before ",
    "as well ",
)
TRIGGER_WORDS = {
    "and",
    "also",
    "another",
    "more",
    "others",
    "any",
    "else",
    "those",
    "these",
    "them",
    "it",
    "they",
    "that",
    "this",
}
TRIGGER_WORDS.update(prefix.strip() for prefix in REFERENCE_PREFIXES)


def configure_opensearch_client(client: OpenSearch) -> None:
    """
    Override the default OpenSearch client (useful for testing).
    """
    global _OPENSEARCH_CLIENT
    _OPENSEARCH_CLIENT = client


class PersistentMemoryDisabled(RuntimeError):
    """Raised instead of opening a client when this process may not touch the shared store.

    ``AGENT_MODE=local`` sets it. Callers that already treat an unreachable store as "carry on
    without memory" keep doing so; the conversation endpoints catch this type specifically so
    they can answer the way a store that is OFF should, rather than with a 500.
    """


def _get_opensearch_client() -> OpenSearch:
    global _OPENSEARCH_CLIENT
    # FIRST, ahead of the cached client: a guard after the cache would be bypassed by any client
    # built before the mode was read. This is the layer that makes local mode a guarantee rather
    # than a convention — the request flag and the endpoint checks above it can each be missed by
    # a new code path, but every read and write of this store comes through here.
    try:
        from agent_runtime import deployment_mode
    except ImportError:  # noqa: BLE001 - memory predates the mode table; never hard-depend
        deployment_mode = None
    allowed = True
    if deployment_mode is not None:
        try:
            allowed = deployment_mode.persistent_memory_allowed()
        except ValueError:
            # An unknown AGENT_MODE raises by design elsewhere; here, refusing is the safe answer.
            allowed = False
    if not allowed:
        raise PersistentMemoryDisabled(
            "AGENT_MODE=local: persistent memory is off, so the conversation store is never "
            "opened. Knowledge-base search is unaffected — it uses its own clients.")
    if _OPENSEARCH_CLIENT is not None:
        return _OPENSEARCH_CLIENT

    # Explicit setting first, then the tier's own cluster. A deployment that has said which
    # PLATFORM_TIER it is has already said which OpenSearch that tier uses, and making it repeat
    # itself is how the two drifted apart: dev's cluster moved hosts and OPENSEARCH_NODE stayed
    # pinned to the old one, which kept answering.
    node = os.getenv("OPENSEARCH_NODE")
    if not node:
        try:
            from agent_runtime import platform_endpoints
            node = platform_endpoints.opensearch_url()
        except Exception:  # noqa: BLE001 - memory predates the tier table; never hard-depend
            node = None
    if not node:
        raise RuntimeError(
            "No OpenSearch host: set OPENSEARCH_NODE, or PLATFORM_TIER to a tier that names one.")

    # Credential from the same place as the host, so flipping PLATFORM_TIER moves both. A tier
    # that changed cluster but kept the password would fail with a 401 that reads as a network
    # problem.
    try:
        from agent_runtime import platform_endpoints
        user, pwd = platform_endpoints.opensearch_credentials()
    except Exception:  # noqa: BLE001 - memory predates the tier table; never hard-depend
        user = os.getenv("OPENSEARCH_USERNAME", "")
        pwd = os.getenv("OPENSEARCH_PASSWORD", "")
    use_ssl = node.lower().startswith("https")

    _OPENSEARCH_CLIENT = OpenSearch(
        hosts=[node],
        http_auth=(user, pwd) if (user or pwd) else None,
        use_ssl=use_ssl,
        verify_certs=False,
        ssl_assert_hostname=False,
        ssl_show_warn=False,
        timeout=30,
        max_retries=2,
        retry_on_timeout=True,
    )
    return _OPENSEARCH_CLIENT


def configure_embedder(embedder: Any) -> None:
    """
    Allow tests or callers to inject a custom embedder compatible with SentenceTransformer.encode.
    """
    global _EMBEDDER
    _EMBEDDER = embedder


def _get_embedder() -> Any:
    global _EMBEDDER
    if _EMBEDDER is not None:
        return _EMBEDDER
    if SentenceTransformer is None:
        raise RuntimeError(
            "SentenceTransformer is unavailable. Install sentence-transformers or configure a custom embedder."
        )

    model_name = EMBEDDING_MODEL or "all-MiniLM-L6-v2"
    try:
        _EMBEDDER = SentenceTransformer(model_name)
    except Exception as exc:  # pragma: no cover - network/model download
        logger.error("Failed to load SentenceTransformer model '%s': %s", model_name, exc)
        raise
    return _EMBEDDER


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _coerce_mapping(value: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


class MemoryAccessDenied(Exception):
    """This conversation belongs to someone else."""


class ConversationDeleted(MemoryAccessDenied):
    """This conversation was deleted, and its id may not be used again, by anyone."""


# A deleted conversation's document is not removed: it is OVERWRITTEN with this one field, a
# tombstone holding no content and no owner. The id itself is then the guard. Every path that
# could re-create a conversation does so by writing to that id (`get_or_create_memory`'s create
# half, `update_memory`, the snapshot PUT's NotFound branch), and each of them reads the id first,
# so each meets the tombstone instead of an empty slot. A hard delete left the slot empty, and a
# second tab's next turn or a turn still in flight elsewhere filled it again (S9.14).
TOMBSTONE_FIELD = "deletedAt"


def _raw_memory(memory_id: str) -> Optional[Dict]:
    """The stored document as it is, tombstone included; None if there is nothing at that id."""
    try:
        return _get_opensearch_client().get(index=MEMORY_INDEX, id=memory_id)["_source"]
    except NotFoundError:
        return None


def _is_tombstone(doc: Optional[Mapping[str, Any]]) -> bool:
    return bool(doc) and doc.get(TOMBSTONE_FIELD) is not None


def is_deleted(memory_id: str) -> bool:
    """Whether this id belongs to a conversation its owner deleted."""
    return _is_tombstone(_raw_memory(memory_id))


def _current_owner() -> Optional[str]:
    """The signed-in user, or None in a deployment that identifies nobody."""
    try:
        from agent_runtime import identity
    except Exception:  # noqa: BLE001 - identity is optional; memory predates it
        return None
    return identity.current_user_id()


def assert_owner(memory_id: str, *, allow_unowned: Optional[bool] = None,
                 allow_missing: bool = False) -> None:
    """Refuse to touch a conversation that belongs to someone else.

    Checked at the EDGE rather than inside every read and write, for one specific reason: a
    mismatched ``get_or_create`` must not fall through to CREATE, because the id it would create
    under is the id of the document it just refused to read — and indexing there overwrites the
    owner's conversation with an empty one. Refusing at the door removes that whole class of
    mistake rather than guarding each door.

    A memory_id is a UUID4 and not guessable, which is why an unowned legacy conversation stays
    reachable during the migration and closes with everything else once strict.

    ``allow_missing`` is for an id the caller is about to CREATE: a chat turn that names its
    conversation only by ``threadId``, which is how every first turn starts. Nothing at the id
    passes; a document someone else owns does not, and neither does a deleted one's tombstone.
    Without it, a missing id reads as "unowned" and strict mode would refuse every first turn.
    """
    caller = _current_owner()
    if not caller:
        return                      # dev / demo / service: no identity, nothing to enforce
    try:
        from agent_runtime import pushed_memory
        if pushed_memory.owner_checked(memory_id):
            # Gateway G3b/G3d: the gateway asserted exactly this id for this turn, with this same
            # function, before it loaded the history. The agent holds no credential to read the
            # store again, and has no need to.
            return
    except ImportError:  # noqa: BLE001 - memory predates the gateway; never hard-depend
        pass
    doc = _raw_memory(memory_id)
    if _is_tombstone(doc):
        # Before the owner test, and for the owner too: the owner deleted it, and a stale tab of
        # theirs is exactly the caller that would otherwise bring it back.
        raise ConversationDeleted(f"conversation {memory_id} was deleted")
    if doc is None and allow_missing:
        return                      # nothing there yet: the turn creates it, under this caller
    if allow_unowned is None:
        try:
            from agent_runtime import identity
            allow_unowned = not identity.token_strict()
        except Exception:  # noqa: BLE001
            allow_unowned = True
    value = (doc or {}).get("owner_id")
    owner = (str(value).strip() or None) if value else None
    if owner is None:
        if not allow_unowned:
            raise MemoryAccessDenied(f"conversation {memory_id} has no owner")
        return
    if owner != caller:
        raise MemoryAccessDenied(f"conversation {memory_id} belongs to another user")


def list_memories(owner_id: Optional[str] = None, *, limit: int = 50) -> List[Dict[str, Any]]:
    """This user's conversations, newest first — the "my conversations" list.

    Returns summaries, never whole transcripts: the caller is rendering a sidebar, and a
    conversation carrying a turn's worth of analysis per entry is not something to fetch fifty
    of to show fifty titles.
    """
    owner = owner_id or _current_owner()
    if not owner:
        return []
    try:
        response = _get_opensearch_client().search(
            index=MEMORY_INDEX,
            body={
                "size": max(1, int(limit)),
                # `.keyword`, not `owner_id`. The index maps strings dynamically, which gives
                # `text` + a `keyword` subfield — and a `term` query against the analysed
                # `text` field compares the whole owner id to individual TOKENS, so a platform
                # id like `http://cilogon.org/serverE/users/137206` is indexed as `http`,
                # `cilogon.org`, `users`, `137206` and matches nothing. The list came back
                # empty for a user with three stored conversations, and every other path —
                # fetching one by id, saving, ownership checks — worked, because they go by
                # document id and never search.
                # Owned by this caller AND actually openable. The list and the detail read
                # two different things: this index holds every memory, including ones the
                # AGENT created mid-turn with no client snapshot, while
                # GET /agent/conversations/<id> serves `session_snapshot` and 404s without
                # one. Listing those produced rows that rendered, reported their age, and
                # could not be opened — the worst kind of entry, because nothing about them
                # says why. A conversation becomes listable exactly when it becomes
                # restorable: when the client has stored its view of it.
                #
                # Either field counts: `session_snapshot_json` is where a record is stored now,
                # and `session_snapshot` is where it was stored before M8.77 and still is on
                # every conversation that has not been saved since. See `_stored_snapshot`.
                "query": {"bool": {
                    "filter": [{"term": {"owner_id.keyword": owner}},
                               {"bool": {"should": [
                                   {"exists": {"field": SNAPSHOT_TEXT_FIELD}},
                                   {"exists": {"field": LEGACY_SNAPSHOT_FIELD}}],
                                   "minimum_should_match": 1}}],
                }},
                "sort": [{"updatedAt": {"order": "desc", "unmapped_type": "date"}}],
                "_source": ["conversationName", "owner_id", "createdAt", "updatedAt", "threadId",
                            "messageCount", "layerCount", "fileCount", "turnKey"],
            },
        )
    except Exception as err:  # noqa: BLE001
        logger.error("Error listing memories for %s: %s", owner, err)
        return []
    # Projected EXPLICITLY rather than spread from _source. `_source` in the query is a request,
    # not a guarantee, and the field this must never leak — chat_history — is the whole
    # transcript. Naming the summary keys means a new field cannot leak by simply existing.
    summary_keys = ("conversationName", "owner_id", "createdAt", "updatedAt", "threadId",
                    "messageCount", "layerCount", "fileCount", "turnKey")
    out: List[Dict[str, Any]] = []
    for hit in (response.get("hits", {}) or {}).get("hits", []) or []:
        source = hit.get("_source") or {}
        out.append({"memoryId": hit.get("_id"),
                    **{k: source.get(k) for k in summary_keys if k in source}})
    return out


# ---------------------------------------------------------------------------
# The client's view of a conversation
# ---------------------------------------------------------------------------
# `chat_history` is the AGENT's memory: what was asked and answered, used to give the next turn
# context. It is not what the user sees. The map UI additionally holds the layers drawn on the
# map, every file uploaded across the session, the selected region and the model used — and a
# conversation restored from `chat_history` alone comes back as a text shell whose answers say
# "you can see these features on the map" beside an empty map.
#
# The client already models this correctly (`map-ui-prototype/src/sessionStore.ts`, written
# server-shaped on purpose), so the server STORES that record rather than reconstructing it from
# tool output. Rebuilding it here would duplicate the client's layer-descriptor rules — which
# geometry is small enough to inline, which layer re-fetches by url — in a second place, where
# they would drift.
#
# The snapshot is client-supplied, so it is treated as data: capped in size, and stripped of the
# fields the server owns. Nothing in it is ever executed or trusted to name its own owner.
_SNAPSHOT_MAX_BYTES_DEFAULT = 5_000_000


def _snapshot_max_bytes() -> int:
    """Read at call time, not frozen at import: a limit that needs a restart to change is a
    limit nobody adjusts when a real conversation turns out to sit just over it."""
    raw = str(os.getenv("AGENT_SESSION_SNAPSHOT_MAX_BYTES") or "").strip()
    try:
        return int(raw) if raw else _SNAPSHOT_MAX_BYTES_DEFAULT
    except ValueError:
        return _SNAPSHOT_MAX_BYTES_DEFAULT

# A conversation's document has two writers, and they can meet: the page saves its transcript as a turn
# begins and when it has ended, and the turn itself is appended. Each writes fields of its own, so a
# write that lost the race is simply made again.
_CONFLICTS = 3

# Server-owned: a client that sends these is ignored, not obeyed.
_SNAPSHOT_RESERVED = {"owner_id", "chat_history", "createdAt", "updatedAt", "_id"}


class SnapshotTooLarge(Exception):
    """The client's conversation record exceeds what this store will hold."""


# The record is stored as ONE JSON string, never as an object for the index to map.
#
# `chat_memory` has no explicit mapping, so OpenSearch typed every field of the record from the
# first conversation that carried it, and a later record that disagrees is refused WHOLE. The
# record's shape is not the client's to promise: it carries each answer's `agent_result`, so the
# shape of tool arguments and results is decided per turn by whichever tool and model ran. On
# 2026-10-08 21:36 UTC `overpass_search` sent `bbox` as the string "-87.93,41.87,..." where an
# earlier turn had sent a float array, and the PUT came back 500 with `mapper_parsing_exception`
# on `session_snapshot.messages.response.agent_result.orchestration_result.analysis_results.
# tool_calls.args.bbox`. The turn never reached History, and the user was told nothing.
#
# A string has one type whatever it holds, so no record can conflict and none adds fields. The
# record had already put 266 fields into the mapping (559 of the 1,000 that `chat_memory` may
# have, counting `.keyword` sub-fields), and every new tool argument name added more; past the
# limit every save would have failed. Nothing searches inside the record, so nothing is lost by
# not indexing its parts: the list filters and sorts on the document's own fields.
SNAPSHOT_TEXT_FIELD = "session_snapshot_json"
# Where records were stored as objects until M8.77. Read, never written, and cleared (null) on
# the next save, so a conversation does not carry a stale second copy.
LEGACY_SNAPSHOT_FIELD = "session_snapshot"


def _encode_snapshot(snapshot: Mapping[str, Any]) -> str:
    return json.dumps(snapshot, ensure_ascii=False, default=str)


def _stored_snapshot(doc: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """The client record in a stored document, from whichever field holds it, or None."""
    text = doc.get(SNAPSHOT_TEXT_FIELD)
    if isinstance(text, str):
        try:
            decoded = json.loads(text)
        except ValueError as err:
            logger.error("Stored conversation record is not JSON: %s", err)
        else:
            if isinstance(decoded, Mapping):
                return dict(decoded)
    legacy = doc.get(LEGACY_SNAPSHOT_FIELD)
    return dict(legacy) if isinstance(legacy, Mapping) else None


def save_session_snapshot(memory_id: str, snapshot: Mapping[str, Any]) -> Dict[str, Any]:
    """Store the client's view of this conversation. Caller must already own it.

    Ownership is NOT re-derived from the snapshot: it is asserted by the caller before this runs
    and the document's own ``owner_id`` is left untouched, so a snapshot cannot hand a
    conversation to someone else by claiming to.
    """
    if is_deleted(memory_id):
        # The route's assert_owner already refuses a tombstone, but only for a caller with an
        # identity; dev, demo and the service key skip it. Without this, the update below would
        # write the client's whole record into the tombstone, under a deleted conversation's id.
        raise ConversationDeleted(f"conversation {memory_id} was deleted")
    clean = {k: v for k, v in dict(snapshot or {}).items() if k not in _SNAPSHOT_RESERVED}
    encoded = _encode_snapshot(clean)
    size = len(encoded.encode("utf-8"))
    limit = _snapshot_max_bytes()
    if size > limit:
        raise SnapshotTooLarge(
            f"conversation record is {size} bytes, over the {limit} limit")
    client = _get_opensearch_client()
    patch: Dict[str, Any] = {SNAPSHOT_TEXT_FIELD: encoded, "updatedAt": _now()}
    # A rename in the client should show up in the conversation list, which sorts and labels on
    # the document's own fields rather than reaching into the snapshot.
    title = clean.get("title")
    if isinstance(title, str) and title.strip():
        patch["conversationName"] = title.strip()
    thread_id = clean.get("threadId")
    if isinstance(thread_id, str) and thread_id.strip():
        patch["threadId"] = thread_id.strip()
    # Counts live on the DOCUMENT, not inside the snapshot, so a history list can show "12
    # messages, 3 layers" without fetching twelve messages and three layers to count them.
    for field, key in (("messageCount", "messages"), ("layerCount", "layers"),
                       ("fileCount", "fileIds")):
        value = clean.get(key)
        patch[field] = len(value) if isinstance(value, (list, tuple)) else 0
    # The turn this conversation was saved waiting for, so that the list can say which reply is still
    # running (gateway/turn_jobs.py). Null once it was saved with the reply.
    patch["turnKey"] = next((m["turnKey"] for m in reversed(clean.get("messages") or [])
                             if isinstance(m, Mapping) and m.get("streaming") and m.get("turnKey")), None)
    # `refresh="wait_for"` because the caller's very next action is to LIST. OpenSearch is
    # near-real-time: an indexed document is not searchable until the next refresh, a second by
    # default, so the client saved a conversation, immediately re-listed, and got back the list
    # without it — the header sat one behind until something re-opened the panel a moment later.
    # Waiting makes the endpoint's contract true: when this returns, the conversation is
    # listable. It costs up to one refresh interval, and it is paid after the turn has already
    # been answered, not on the streaming path.
    try:
        # The legacy object is cleared in the same write: null is accepted by any field, and a
        # conversation saved since M8.77 then holds one copy of its record, not two.
        client.update(index=MEMORY_INDEX, id=memory_id, refresh="wait_for", retry_on_conflict=_CONFLICTS,
                      body={"doc": {**patch, LEGACY_SNAPSHOT_FIELD: None}})
    except NotFoundError:
        owner = _current_owner()
        client.index(index=MEMORY_INDEX, id=memory_id, refresh="wait_for",
                     body={"conversationName": patch.get("conversationName")
                           or f"conversation-{memory_id}",
                           "chat_history": [], "owner_id": owner,
                           "createdAt": patch["updatedAt"], **patch})
    return {"memoryId": memory_id, "bytes": size}


# ---------------------------------------------------------------------------
# Raw trace events
# ---------------------------------------------------------------------------
# The client's snapshot stores a RENDERED trace: tool names with arguments truncated at the
# display cap, results as headlines ("1 feature · 0.4s"). That is the right thing to show a
# person and the wrong thing to reproduce a turn from. These are the events as emitted --
# full arguments, full outcomes -- which is what a failure needs to be re-run and what a
# benchmark case needs to be built from.

_TRACE_MAX_BYTES_DEFAULT = 2_000_000


def _trace_max_bytes() -> int:
    raw = str(os.getenv("AGENT_TRACE_MAX_BYTES") or "").strip()
    try:
        return int(raw) if raw else _TRACE_MAX_BYTES_DEFAULT
    except ValueError:
        return _TRACE_MAX_BYTES_DEFAULT


def _trace_timeout_seconds() -> float:
    """How long a trace write may hold the turn, from ``AGENT_TRACE_TIMEOUT_SECONDS``."""
    raw = str(os.getenv("AGENT_TRACE_TIMEOUT_SECONDS") or "").strip()
    try:
        return max(0.5, float(raw)) if raw else 5.0
    except ValueError:
        return 5.0


def _fit_events(events: List[Any], limit: int) -> tuple:
    """Trim from the MIDDLE until the batch fits, and say how much went.

    Dropping the tail would lose the outcome and dropping the head would lose the question;
    a turn that blew the limit did so in its middle, which is usually a retry loop repeating
    itself. Returns ``(kept, dropped)``.
    """
    import json as _json

    def size(items: List[Any]) -> int:
        return len(_json.dumps(items, default=str).encode("utf-8"))

    if size(events) <= limit:
        return events, 0
    head, tail, dropped = 20, 20, 0
    while len(events) > head + tail:
        cut = max(1, (len(events) - head - tail) // 2)
        events = events[:head] + events[head + cut:]
        dropped += cut
        if size(events) <= limit:
            return events, dropped
    # Still over with only head+tail left: the individual events are the problem, not the count.
    while events and size(events) > limit:
        events = events[:-1]
        dropped += 1
    return events, dropped


def save_turn_trace(memory_id: str, *, thread_id: Optional[str], query: str,
                    events: List[Any], answer: Optional[str] = None,
                    model: Optional[str] = None, provider: Optional[str] = None,
                    usage: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Store one turn's raw events. Caller must already own the conversation.

    Never raises: a trace is diagnostic, and losing the answer because the diagnostics could not
    be written would invert the priority. Failures are logged and reported in the return value.
    """
    try:
        deleted = is_deleted(memory_id)
    except Exception as err:  # noqa: BLE001 - an unreadable parent is no reason to drop a trace
        logger.warning("Could not check %s before storing its trace: %s", memory_id, err)
        deleted = False
    if deleted:
        # A turn that was running when its conversation was deleted ends here. Stored, its trace
        # would be an orphan: the delete already took every trace, and the traces route checks
        # the parent, which a tombstone leaves without an owner.
        logger.info("Trace not stored: conversation %s was deleted during the turn", memory_id)
        return {"stored": False, "reason": "conversation_deleted"}
    doc_id = f"{memory_id}:{uuid.uuid4().hex[:12]}"
    kept, dropped = _fit_events(list(events or []), _trace_max_bytes())
    body = {
        "memory_id": memory_id,
        "thread_id": thread_id,
        "owner_id": _current_owner(),
        "query": query,
        "answer": answer,
        "model": model,
        "provider": provider,
        "event_count": len(kept),
        "dropped_count": dropped,
        "events": kept,
        "createdAt": _now(),
    }
    if usage:
        # The whole cost record, per-call rows included. An unmapped field, so
        # fit_trace_document stores it as JSON text (see trace_mapping).
        body["usage"] = usage
    try:
        # Fitted to the index's mapping, because a field of the wrong type rejects the WHOLE
        # document: a tool called with no arguments sent `args: {}` to a `text` field and lost
        # 30 turns' traces before anyone looked. See `trace_mapping` for the rules.
        body = fit_trace_document(body)
    except Exception as err:  # noqa: BLE001 - an unfittable trace is still worth attempting
        logger.warning("Could not fit trace for %s to the index mapping: %s", memory_id, err)
    try:
        # NO `refresh="wait_for"` here, unlike the snapshot. That flag exists for save-then-list,
        # and the client re-lists conversations the instant a turn ends; nothing lists traces —
        # they are read later, by someone debugging. Waiting buys nothing and costs everything
        # when the index is unhealthy: measured against a RED `chat_traces` (the cluster was out
        # of disk and could not allocate its shard), `wait_for` blocked until the 30-second
        # client timeout, once per turn, after the answer had already been delivered.
        #
        # The short `request_timeout` is the second half of that lesson. Diagnostics must fail
        # FAST as well as fail alone: a sick cluster should cost a turn a few seconds, not
        # thirty, and the trace is the thing worth giving up.
        _get_opensearch_client().index(index=TRACE_INDEX, id=doc_id, body=body,
                                       request_timeout=_trace_timeout_seconds())
    except Exception as err:  # noqa: BLE001 - diagnostics must not break a turn
        logger.warning("Failed to store trace for %s: %s", memory_id, err)
        return {"stored": False, "error": str(err)}
    return {"stored": True, "traceId": doc_id, "eventCount": len(kept), "dropped": dropped}


def list_turn_traces(memory_id: str, *, limit: int = 20,
                     include_events: bool = False) -> List[Dict[str, Any]]:
    """Every recorded turn of one conversation, newest first. Caller must already own it."""
    source = ["memory_id", "thread_id", "query", "answer", "model", "provider",
              "event_count", "dropped_count", "createdAt"]
    if include_events:
        source.append("events")
    try:
        response = _get_opensearch_client().search(
            index=TRACE_INDEX,
            body={
                "size": max(1, int(limit)),
                # `.keyword` for the same reason `list_memories` needs it: these ids are URLs
                # and slugs, and a term query on an analysed field matches tokens, not values.
                "query": {"term": {"memory_id.keyword": memory_id}},
                "sort": [{"createdAt": {"order": "desc", "unmapped_type": "date"}}],
                "_source": source,
            },
        )
    except Exception as err:  # noqa: BLE001
        logger.error("Error listing traces for %s: %s", memory_id, err)
        return []
    out: List[Dict[str, Any]] = []
    for hit in (response.get("hits", {}) or {}).get("hits", []) or []:
        src = hit.get("_source") or {}
        out.append({"traceId": hit.get("_id"), **{k: src.get(k) for k in source if k in src}})
    return out


def get_turn_trace(trace_id: str) -> Optional[Dict[str, Any]]:
    """One recorded turn, events included. Caller must already own the conversation."""
    try:
        doc = _get_opensearch_client().get(index=TRACE_INDEX, id=trace_id)["_source"]
    except NotFoundError:
        return None
    except Exception as err:  # noqa: BLE001
        logger.error("Error reading trace %s: %s", trace_id, err)
        return None
    return {"traceId": trace_id, **dict(doc)}


def get_session_snapshot(memory_id: str) -> Optional[Dict[str, Any]]:
    """The client's stored view of this conversation, or None. Caller must already own it."""
    doc = get_memory(memory_id)
    if not doc:
        return None
    snapshot = _stored_snapshot(doc)
    if snapshot is None:
        return None
    return {**snapshot, "memoryId": memory_id,
            "title": doc.get("conversationName") or snapshot.get("title"),
            "createdAt": doc.get("createdAt"), "updatedAt": doc.get("updatedAt")}


def create_memory(conversation_name: str, owner_id: Optional[str] = None) -> str:
    memory_id = str(uuid.uuid4())
    stamp = _now()
    new_memory = {"conversationName": conversation_name, "chat_history": [],
                  "owner_id": owner_id or _current_owner(),
                  "createdAt": stamp, "updatedAt": stamp}
    _get_opensearch_client().index(index=MEMORY_INDEX, id=memory_id, body=new_memory)
    return memory_id


def get_or_create_memory(memory_id: str) -> Dict:
    client = _get_opensearch_client()
    try:
        response = client.get(index=MEMORY_INDEX, id=memory_id)
        if _is_tombstone(response["_source"]):
            # The chat edge refuses this for a caller with an identity; this catches a turn that
            # passed the edge before the delete, and callers with no identity.
            raise ConversationDeleted(f"conversation {memory_id} was deleted")
        return response["_source"]
    except NotFoundError:
        # Claiming the id on creation is what stops a later caller inheriting this conversation
        # simply by knowing its id.
        stamp = _now()
        new_memory = {"conversationName": f"conversation-{memory_id}", "chat_history": [],
                      "owner_id": _current_owner(),
                      "createdAt": stamp, "updatedAt": stamp}
        client.index(index=MEMORY_INDEX, id=memory_id, body=new_memory)
        return new_memory


def get_memory(memory_id: str) -> Optional[Dict]:
    try:
        response = _get_opensearch_client().get(index=MEMORY_INDEX, id=memory_id)
        # A tombstone is a deleted conversation; to anything reading its content it is not there.
        return None if _is_tombstone(response["_source"]) else response["_source"]
    except NotFoundError:
        logger.info("Memory not found for ID %s", memory_id)
        return None
    except Exception as err:
        logger.error("Error fetching memory %s: %s", memory_id, err)
        raise


def update_memory(
    memory_id: str,
    user_query: str,
    message_id: str,
    answer: str,
    elements: List[Dict],
    ratings: Optional[Dict] = None,
    usage: Optional[Dict[str, Any]] = None,
) -> None:
    try:
        client = _get_opensearch_client()
        doc = client.get(index=MEMORY_INDEX, id=memory_id)
        if _is_tombstone(doc["_source"]):
            # A turn in flight when its conversation was deleted. Writing its answer back would
            # put content into the tombstone, under the id of a conversation the user deleted.
            raise ConversationDeleted(f"conversation {memory_id} was deleted")
        chat_history = doc["_source"].get("chat_history", [])

        entry = {
            "userQuery": user_query,
            "messageId": message_id,
            "answer": answer,
            "elements": elements,
        }
        if ratings:
            entry["ratings"] = ratings
        # What this turn cost, in the type-stable compact form (model_pricing.memory_summary):
        # chat_memory maps new fields dynamically, so a value's first type is its type for good.
        try:
            from agent_runtime.model_pricing import memory_summary

            kept_usage = memory_summary(usage)
        except Exception:  # noqa: BLE001 - a cost record must never cost the turn
            kept_usage = None
        if kept_usage:
            entry["usage"] = kept_usage

        chat_history.append(entry)
        # `updatedAt` is what orders the user's conversation list; without it every conversation
        # sorts equal and the list is arbitrary. `owner_id` is written only when the document
        # does not already have one, so a write can never move a conversation between users.
        patch: Dict[str, Any] = {"chat_history": chat_history, "updatedAt": _now()}
        existing_owner = doc["_source"].get("owner_id")
        existing_owner = str(existing_owner).strip() if existing_owner else ""
        # Attributed only if the document has no owner yet, so a write can never move a
        # conversation between users — a mismatched caller is refused upstream by assert_owner,
        # and this is the second half of that guarantee rather than a repeat of it.
        if not existing_owner:
            owner = _current_owner()
            if owner:
                patch["owner_id"] = owner
        client.update(index=MEMORY_INDEX, id=memory_id, body={"doc": patch}, retry_on_conflict=_CONFLICTS)
    except Exception as err:
        logger.error("Error updating memory %s: %s", memory_id, err)
        raise


def truncate_memory(memory_id: str, keep: int) -> int:
    """Keep the first ``keep`` entries of a conversation's history and drop the rest: the user
    rewound to an earlier message to edit it (architecture stage 183). Returns how many went.

    The snapshot the client renders is not touched here: the client writes it whole after the
    edited turn, as after any turn."""
    client = _get_opensearch_client()
    doc = client.get(index=MEMORY_INDEX, id=memory_id)
    if _is_tombstone(doc["_source"]):
        raise ConversationDeleted(f"conversation {memory_id} was deleted")
    chat_history = list(doc["_source"].get("chat_history", []))
    keep = max(0, int(keep))
    if len(chat_history) <= keep:
        return 0
    client.update(index=MEMORY_INDEX, id=memory_id, retry_on_conflict=_CONFLICTS,
                  body={"doc": {"chat_history": chat_history[:keep], "updatedAt": _now()}})
    return len(chat_history) - keep


def delete_memory(memory_id: str) -> None:
    try:
        _get_opensearch_client().delete(index=MEMORY_INDEX, id=memory_id)
        logger.info("Memory deleted for ID %s", memory_id)
    except NotFoundError:
        logger.warning("Memory ID %s not found for deletion.", memory_id)
    except Exception as err:
        logger.error("Error deleting memory %s: %s", memory_id, err)
        raise


def delete_conversation(memory_id: str) -> Dict[str, Any]:
    """Delete one conversation for good: its recorded turns, then the conversation itself, whose
    document is replaced by a content-free tombstone so that the id cannot be re-created.

    Caller must already own it. Returns ``{"deleted": bool, "traces": n}`` (and, when it was
    deleted, the ``threadId`` it ran under); ``deleted`` is False
    only when the conversation was already gone. Raises if either store refuses, leaving the
    conversation in place so the same request can be retried.

    TRACES FIRST, because a trace's access is its conversation's (the traces route checks the
    parent, not the trace). With the conversation gone and its traces left behind, the parent has
    no owner, so ``assert_owner`` lets anyone holding the id through while
    ``AGENT_TOKEN_STRICT=0``, and the traces are the whole question and answer of every turn.
    Deleted in the other order, a failure halfway would leave exactly that. In this order it
    leaves an owned conversation with fewer traces, which a retry finishes.

    The tombstone stays. It holds one timestamp, no owner and no content, which is less than the
    deletion's own log line; and a conversation id is a random UUID that nobody legitimately
    reuses, so refusing it forever costs nothing, while letting the refusal lapse would reopen the
    stale-tab case for a tab left open past the expiry.

    Files are NOT deleted. A file id is printed into answers as a download link and can be used
    by the owner's other conversations, so a conversation does not own its files.
    """
    client = _get_opensearch_client()
    try:
        # `.keyword` for the reason `list_turn_traces` gives: a memory id tokenises on its hyphens,
        # and a term query on the analysed field would match nothing and delete nothing, silently.
        # `conflicts="proceed"`: a turn still being recorded must not abort the whole delete.
        result = client.delete_by_query(
            index=TRACE_INDEX,
            body={"query": {"term": {"memory_id.keyword": memory_id}}},
            conflicts="proceed", refresh=True)
    except NotFoundError:
        result = {"deleted": 0}         # no trace index yet: nothing was ever recorded
    if result.get("failures"):
        raise RuntimeError(f"could not delete every trace of {memory_id}: "
                           f"{len(result['failures'])} failed")
    traces = int(result.get("deleted") or 0)
    existing = _raw_memory(memory_id)
    if existing is None or _is_tombstone(existing):
        return {"deleted": False, "traces": traces}
    # OVERWRITTEN, not deleted: `index` replaces the whole document, so the history, the
    # snapshot and the owner are gone in this one write, and what is left is the tombstone that
    # stops this id being re-created (see TOMBSTONE_FIELD). It is never listed: the list filters
    # on an owner and a snapshot, and it has neither.
    # `refresh="wait_for"` for the snapshot's reason, in reverse: the client re-lists the moment
    # this returns, and the overwrite is not visible to search until the next refresh, so without
    # it the conversation it just deleted comes straight back in the list.
    client.index(index=MEMORY_INDEX, id=memory_id, refresh="wait_for",
                 body={TOMBSTONE_FIELD: _now()})
    # The thread id the conversation ran under, so the caller can drop the agent's own durable
    # log of it (agent_runtime/conversation_log.py), which is keyed by thread, not by memory id.
    thread_id = existing.get("threadId")
    return {"deleted": True, "traces": traces,
            "threadId": thread_id if isinstance(thread_id, str) else None}


def _needs_context(new_query: str) -> bool:
    lowered = new_query.strip().lower()
    if not lowered:
        return False
    if any(lowered.startswith(prefix) for prefix in REFERENCE_PREFIXES):
        return True
    tokens = set(lowered.split())
    if tokens & TRIGGER_WORDS:
        return True
    if _PRONOUN_PATTERN.search(lowered):
        return True
    return False


def _cosine_similarity(vec_a, vec_b) -> float:
    vec_a = [float(x) for x in vec_a]
    vec_b = [float(x) for x in vec_b]
    dot_val = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = sqrt(sum(a * a for a in vec_a)) or 1e-12
    norm_b = sqrt(sum(b * b for b in vec_b)) or 1e-12
    return dot_val / (norm_a * norm_b)


def _select_relevant_context(chat_history: List[Dict], new_query: str, top_n: int = 3) -> List[str]:
    candidates = [entry.get("userQuery", "") for entry in chat_history if entry.get("userQuery")]
    if not candidates or top_n <= 0:
        return []

    embedder = _get_embedder()
    new_vector = embedder.encode(new_query, convert_to_numpy=True)
    candidate_vectors = embedder.encode(candidates, convert_to_numpy=True)

    scores = [_cosine_similarity(new_vector, candidate_vec) for candidate_vec in candidate_vectors]
    ranked = sorted(zip(scores, candidates), key=lambda item: item[0], reverse=True)

    selected: List[str] = []
    threshold = float(os.getenv("MEMORY_CONTEXT_THRESHOLD", "0.35") or 0.35)
    for score, query in ranked:
        if score < threshold:
            continue
        selected.append(query)
        if len(selected) >= top_n:
            break
    return selected


def _keyword_summary(text: str, max_words: int = 6) -> str:
    tokens = re.findall(r"[a-zA-Z0-9']+", text.lower())
    stopwords = {
        "the",
        "a",
        "an",
        "is",
        "are",
        "about",
        "any",
        "what",
        "who",
        "where",
        "when",
        "how",
        "why",
        "and",
        "or",
        "to",
        "for",
        "on",
        "in",
        "of",
        "show",
        "tell",
        "give",
        "find",
        "does",
        "do",
    }
    keywords: List[str] = []
    for token in tokens:
        if token in stopwords:
            continue
        if token not in keywords:
            keywords.append(token)
        if len(keywords) >= max_words:
            break
    return " ".join(keywords)


def _rewrite_with_context(context_queries: List[str], followup: str) -> str:
    if not context_queries:
        return followup.strip()

    context_focus_parts = []
    for query in context_queries:
        summary = _keyword_summary(query) or query.strip()
        if summary:
            context_focus_parts.append(summary)

    if not context_focus_parts:
        context_focus_parts = [query.strip() for query in context_queries if query.strip()]

    context_focus = " ; ".join(context_focus_parts)
    followup_clean = followup.strip()

    if _PRONOUN_PATTERN.search(followup_clean.lower()):
        merged = _PRONOUN_PATTERN.sub(context_focus, followup_clean)
    else:
        merged = f"{context_focus} {followup_clean}"

    normalized = " ".join(merged.split())
    words = normalized.split()
    if len(words) > 12:
        normalized = " ".join(words[:12])
    return normalized


def form_comprehensive_user_query(memory_id: str, new_user_query: str, recent_k: Optional[int] = None) -> Optional[str]:
    try:
        memory = get_memory(memory_id)
        if not memory:
            return None

        chat_history = memory.get("chat_history", [])
        if recent_k is not None and recent_k > 0:
            chat_history = chat_history[-recent_k:]

        clean_query = new_user_query.strip()
        if not chat_history or not _needs_context(clean_query):
            return clean_query

        context_queries = _select_relevant_context(chat_history, clean_query)
        if not context_queries:
            return clean_query

        return _rewrite_with_context(context_queries, clean_query)
    except Exception as err:
        logger.error("Error forming comprehensive user query: %s", err)
        raise


def initialize_state(
    user_input: str,
    *,
    memory_id: Optional[str] = None,
    session_context: Optional[Mapping[str, Any]] = None,
    params: Optional[Mapping[str, Any]] = None,
    recent_k: Optional[int] = None,
    extra_state: Optional[Mapping[str, Any]] = None,
) -> AgentState:
    """
    Construct an AgentState from raw user input, optionally enriching the query with stored chat memory.
    """
    raw_user_input = str(user_input or "")
    trimmed_input = raw_user_input.strip()
    effective_input = trimmed_input or raw_user_input
    resolved_query = effective_input

    memory_meta: Dict[str, Any] = {}
    if memory_id:
        memory_meta["memory_id"] = memory_id
        if recent_k is not None:
            memory_meta["recent_k"] = recent_k
        try:
            augmented = form_comprehensive_user_query(memory_id, effective_input, recent_k=recent_k)
        except Exception as exc:
            memory_meta["error"] = str(exc)
            logger.warning("Memory augmentation failed for %s: %s", memory_id, exc)
        else:
            if augmented:
                resolved_candidate = str(augmented).strip()
                resolved_query = resolved_candidate or str(augmented)
                memory_meta["augmented_query"] = resolved_query
                if resolved_query != effective_input:
                    memory_meta["original_query"] = effective_input
            else:
                memory_meta["augmented_query"] = None

    query_information: Dict[str, Any] = {"raw_text": resolved_query, "original_user_input": raw_user_input}
    if effective_input and effective_input != resolved_query:
        query_information["initial_query"] = effective_input
    if memory_meta:
        query_information["memory"] = memory_meta

    state: MutableMapping[str, Any] = {
        "query_information": query_information,
        "session_context": _coerce_mapping(session_context),
        "params": {**DEFAULT_STATE_PARAMS, **_coerce_mapping(params)},
        "evidence": {"retrieved_documents": [], "sources": {}},
        "answer": {"final_composed_answer": None, "citations": [], "confidence_score": None},
        "planner_reasoning": {},
        "safety_checks": {},
        "trace_observability": {},
    }

    if memory_id:
        state["session_context"].setdefault("memory_id", memory_id)

    if extra_state:
        for key, value in extra_state.items():
            if key in ("query_information", "session_context", "params") and isinstance(value, Mapping):
                state[key].update(dict(value))
            else:
                state[key] = value

    shaped = ensure_state_shapes(state)
    shaped["query_information"].setdefault("query", shaped["query_information"]["raw_text"])

    trace = shaped.setdefault("trace_observability", {})
    if memory_meta:
        trace["memory_initialization"] = memory_meta
    elif memory_id:
        trace["memory_initialization"] = {"memory_id": memory_id, "augmented_query": None}

    return shaped  # type: ignore[return-value]


def update_rating(memory_id: str, message_id: str, ratings: Dict) -> None:
    try:
        script = {
            "script": {
                "lang": "painless",
                "source": """
                    boolean found = false;
                    for (item in ctx._source.chat_history) {
                      if (item.messageId == params.mid) {
                        item.ratings = params.ratings;
                        found = true;
                        break;
                      }
                    }
                    if (!found) ctx.op = 'none';
                """,
                "params": {"mid": message_id, "ratings": ratings},
            }
        }
        _get_opensearch_client().update(index=MEMORY_INDEX, id=memory_id, body=script, refresh=False)
    except Exception as err:
        logger.error("update_rating error for memory %s: %s", memory_id, err)
        raise


__all__ = [
    "configure_embedder",
    "configure_opensearch_client",
    "ConversationDeleted",
    "create_memory",
    "delete_conversation",
    "delete_memory",
    "form_comprehensive_user_query",
    "get_memory",
    "get_or_create_memory",
    "initialize_state",
    "is_deleted",
    "update_memory",
    "update_rating",
]
