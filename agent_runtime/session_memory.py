"""Process-local, per-``thread_id`` conversation memory.

This is the session-local analogue of the durable OpenSearch store in
``rag_pipeline/memory_module.py``.  The two layers are intentionally distinct:

* **Persistent memory** (OpenSearch, gated by ``use_persistent_memory``) is the
  durable record that survives process restarts.
* **Session memory** (this module) preserves conversation turns *within a single
  process lifetime* keyed by ``thread_id`` so that, even when persistent memory is
  switched OFF, follow-up turns ("show me the code", "explain that") still see the
  prior conversation.

With ``AGENT_CONVERSATION_LOG=1`` (stage 135) every append here is also written to the
conversation's durable log (``agent_runtime/conversation_log.py``), and a read takes the log's
copy when it holds at least as much as this process does. The turns, the attached files and the
ledger then survive a restart and are the same on every worker.

Both layers store turns in the same shape — ``{"userQuery": ..., "answer": ...}`` —
so ``agent_chat_service._build_chat_history`` can consume either one transparently.

The store is bounded (per-thread turn cap + global LRU thread cap) to avoid
unbounded growth in a long-lived process, and is thread-safe (the streaming and
non-streaming entry points may run concurrently).

Multi-worker contract
----------------------
This store (and the LangGraph ``BoundedInMemorySaver`` checkpointer in
``executor_factory``) are **process-local**. Across multiple server workers,
multi-turn continuity is only guaranteed when EITHER:

* requests for a given conversation are routed to the same worker (sticky
  sessions, keyed on ``thread_id`` / ``memory_id``), OR
* persistent memory is enabled (``use_persistent_memory`` → OpenSearch), which is
  shared across workers and survives restarts.

Without one of those, a follow-up turn handled by a different worker will not see
the prior conversation. Single-worker / sticky deployments need no extra config.
"""

from __future__ import annotations

import os
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional

_LOCK = threading.RLock()
# Insertion-ordered so we can evict the least-recently-used thread first.
_STORE: "OrderedDict[str, List[Dict[str, Any]]]" = OrderedDict()
# Per-thread set of file_ids attached anywhere in the session, so an upload from one
# turn stays accessible to the agent on later turns ("visualize it" / "execute it").
_FILES: "OrderedDict[str, List[str]]" = OrderedDict()

# What the agent DID, as opposed to what it said. The turn store above keeps
# {userQuery, answer} — prose — so everything a tool produced is discarded at the end of the
# turn. Observed: a clay embedding was computed with pixel_ground_m in its result, the user
# asked "original resolution or downsampled?" on the next turn, and the supervisor (which sees
# no prior-turn state) routed to search because as far as it could tell nothing had happened.
# Forty-nine keyword searches later the payload exceeded the model's context window and the
# turn died. The answer had been in hand the whole time; nothing remembered it.
_ACTIONS: "OrderedDict[str, List[Dict[str, Any]]]" = OrderedDict()

# Where each turn began, for rewinding (stage 183): one mark per turn with the ABSOLUTE length of
# each list above (what was trimmed off the front by a cap is counted in _DROPPED), so a cap that
# drops old entries does not move where a later turn began.
_MARKS: "OrderedDict[str, List[Dict[str, Any]]]" = OrderedDict()
_DROPPED: Dict[str, Dict[str, int]] = {}

_DEFAULT_MAX_TURNS = 50
_DEFAULT_MAX_THREADS = 500
_DEFAULT_MAX_FILES = 50
# Rows, not turns: one substantial turn can be a dozen tool calls. Small on purpose — this is
# injected into a routing decision, and a ledger that crowds the window recreates the very
# failure it exists to prevent.
_DEFAULT_MAX_ACTIONS = 80


def _max_files() -> int:
    try:
        return max(1, int(os.getenv("AGENT_SESSION_MEMORY_MAX_FILES", str(_DEFAULT_MAX_FILES))))
    except (TypeError, ValueError):
        return _DEFAULT_MAX_FILES


def _max_actions() -> int:
    try:
        return max(1, int(os.getenv("AGENT_SESSION_MEMORY_MAX_ACTIONS", str(_DEFAULT_MAX_ACTIONS))))
    except (TypeError, ValueError):
        return _DEFAULT_MAX_ACTIONS


def _max_turns() -> int:
    try:
        return max(1, int(os.getenv("AGENT_SESSION_MEMORY_MAX_TURNS", str(_DEFAULT_MAX_TURNS))))
    except (TypeError, ValueError):
        return _DEFAULT_MAX_TURNS


def _max_threads() -> int:
    try:
        return max(1, int(os.getenv("AGENT_SESSION_MEMORY_MAX_THREADS", str(_DEFAULT_MAX_THREADS))))
    except (TypeError, ValueError):
        return _DEFAULT_MAX_THREADS


def _logged(thread_id: str, field: str, held: int, cap: int) -> Optional[List[Any]]:
    """The conversation log's copy of one of this module's lists, capped as memory is, when the
    log holds at least as many entries as this process does. None otherwise: the log is off, has
    nothing for this conversation, or missed a write this process still remembers."""
    from agent_runtime import conversation_log

    found = conversation_log.view(thread_id)
    if found is None:
        return None
    rows = getattr(found, field)
    if not rows or len(rows) < held:
        return None
    return list(rows[-cap:])


def _log(thread_id: str, kind: str, data: Dict[str, Any]) -> None:
    from agent_runtime import conversation_log

    conversation_log.append(thread_id, kind, data)


def get_session_history(thread_id: Optional[str]) -> List[Dict[str, Any]]:
    """Return a copy of the recorded turns for *thread_id* (oldest first).

    Returns an empty list when *thread_id* is falsy or unknown.
    """
    if not thread_id:
        return []
    with _LOCK:
        turns = _STORE.get(thread_id)
        if turns:
            _STORE.move_to_end(thread_id)  # mark as recently used
        held = [dict(turn) for turn in turns or []]
    logged = _logged(thread_id, "turns", len(held), _max_turns())
    return [dict(t) for t in logged] if logged is not None else held


def _answer_of(entry: Any) -> Optional[str]:
    """The answer an entry of a chat history holds, or None when it is the user's message.
    Entries come as ``{"role", "content"}`` (the chat service), ``{"userQuery", "answer"}``
    (this store, the conversation store) or LangChain messages."""
    if isinstance(entry, dict):
        if "answer" in entry or "userQuery" in entry:
            return str(entry.get("answer") or "")
        role = str(entry.get("role") or entry.get("type") or "").lower()
        return str(entry.get("content") or "") if role in {"assistant", "ai"} else None
    role = str(getattr(entry, "type", "") or getattr(entry, "role", "")).lower()
    return str(getattr(entry, "content", "") or "") if role in {"assistant", "ai"} else None


def previous_answer(thread_id: Optional[str], chat_history: Optional[List[Any]] = None
                    ) -> Optional[str]:
    """What the conversation's previous turn answered, or None when there was none.

    ``chat_history`` is the history this turn was given, which is the authority when present:
    where the conversation is saved to the conversation store, a turn is NOT recorded here
    (``agent_chat_service`` appends to this store only when that save did not happen), so this
    store alone never sees the previous turn. Measured on the prototype (stage 323): every turn
    ended on an approval question, the user approved, and the reply was never joined to it.
    Without a given history this store is read, as before."""
    if chat_history:
        return _answer_of(list(chat_history)[-1])
    history = get_session_history(thread_id)
    return str(history[-1].get("answer") or "") if history else None


def build_session_memory_doc(thread_id: Optional[str]) -> Dict[str, Any]:
    """Return a ``memory_doc``-shaped dict ``{"chat_history": [...]}``.

    This mirrors the shape returned by ``rag_pipeline.memory_module.get_memory`` so
    it can be fed directly to ``agent_chat_service._build_chat_history``.
    """
    return {"chat_history": get_session_history(thread_id)}


def append_session_turn(thread_id: Optional[str], user_query: str, answer: str) -> None:
    """Record one conversation turn for *thread_id*.

    No-op when *thread_id* is falsy (there is no stable key to attach the turn to).
    Enforces the per-thread turn cap and the global LRU thread cap.
    """
    if not thread_id:
        return
    entry = {"userQuery": str(user_query or ""), "answer": str(answer or "")}
    with _LOCK:
        turns = _STORE.get(thread_id)
        if turns is None:
            turns = []
            _STORE[thread_id] = turns
        turns.append(entry)

        max_turns = _max_turns()
        if len(turns) > max_turns:
            _dropped(thread_id, "turns", len(turns) - max_turns)
            del turns[: len(turns) - max_turns]

        _STORE.move_to_end(thread_id)  # most-recently used

        max_threads = _max_threads()
        while len(_STORE) > max_threads:
            _evicted(_STORE.popitem(last=False)[0])  # evict least-recently used
    _log(thread_id, "turn", entry)


def get_session_files(thread_id: Optional[str]) -> List[str]:
    """Return file_ids attached anywhere in this session (oldest first)."""
    if not thread_id:
        return []
    with _LOCK:
        ids = _FILES.get(thread_id)
        if ids:
            _FILES.move_to_end(thread_id)
        held = list(ids or [])
    logged = _logged(thread_id, "files", len(held), _max_files())
    return list(logged) if logged is not None else held


def append_session_files(thread_id: Optional[str], file_ids: Optional[List[str]]) -> None:
    """Record file_ids attached this turn so later turns can still reach them.

    Deduped (preserving order), bounded per-thread and globally (LRU). No-op when
    *thread_id* is falsy or no file_ids are given.
    """
    ids = [str(f).strip() for f in (file_ids or []) if str(f).strip()]
    if not thread_id or not ids:
        return
    with _LOCK:
        cur = _FILES.get(thread_id)
        if cur is None:
            cur = []
            _FILES[thread_id] = cur
        added = [f for f in dict.fromkeys(ids) if f not in cur]
        cur.extend(added)
        max_files = _max_files()
        if len(cur) > max_files:
            _dropped(thread_id, "files", len(cur) - max_files)
            del cur[: len(cur) - max_files]
        _FILES.move_to_end(thread_id)
        max_threads = _max_threads()
        while len(_FILES) > max_threads:
            _evicted(_FILES.popitem(last=False)[0])
    if added:
        _log(thread_id, "files", {"ids": added})


def get_session_actions(thread_id: Optional[str]) -> List[Dict[str, Any]]:
    """What this conversation has already DONE, oldest first."""
    if not thread_id:
        return []
    with _LOCK:
        rows = _ACTIONS.get(thread_id)
        if rows:
            _ACTIONS.move_to_end(thread_id)
        held = [dict(r) for r in rows or []]
    logged = _logged(thread_id, "actions", len(held), _max_actions())
    return [dict(r) for r in logged] if logged is not None else held


def append_session_actions(thread_id: Optional[str],
                           actions: Optional[List[Dict[str, Any]]]) -> None:
    """Record what this turn's tools did, so a later turn need not redo it.

    Working context for routing, with the same lifetime and bounds as the turn store beside it:
    process-local unless the conversation log is on.
    """
    rows = [dict(a) for a in (actions or []) if isinstance(a, dict)]
    if not thread_id or not rows:
        return
    with _LOCK:
        cur = _ACTIONS.get(thread_id)
        if cur is None:
            cur = []
            _ACTIONS[thread_id] = cur
        cur.extend(rows)
        max_actions = _max_actions()
        if len(cur) > max_actions:
            # Drop the OLDEST: a follow-up is nearly always about recent work.
            _dropped(thread_id, "actions", len(cur) - max_actions)
            del cur[: len(cur) - max_actions]
        _ACTIONS.move_to_end(thread_id)
        max_threads = _max_threads()
        while len(_ACTIONS) > max_threads:
            _evicted(_ACTIONS.popitem(last=False)[0])
    _log(thread_id, "actions", {"rows": rows})


def clear_session(thread_id: Optional[str]) -> None:
    """Drop all recorded turns, files and actions for *thread_id* (no-op if unknown)."""
    if not thread_id:
        return
    with _LOCK:
        _STORE.pop(thread_id, None)
        _FILES.pop(thread_id, None)
        _ACTIONS.pop(thread_id, None)
        _MARKS.pop(thread_id, None)
        _DROPPED.pop(thread_id, None)
    _log(thread_id, "cleared", {})


# --- where each turn began (stage 183) ----------------------------------------------------------

def _dropped(thread_id: str, field: str, n: int) -> None:
    counts = _DROPPED.setdefault(thread_id, {})
    counts[field] = counts.get(field, 0) + n


def _evicted(thread_id: str) -> None:
    """A thread one of the lists evicted: its marks no longer line up with what is held."""
    _MARKS.pop(thread_id, None)
    _DROPPED.pop(thread_id, None)


def _absolute(thread_id: str, field: str, held: Dict[str, List[Any]]) -> int:
    return _DROPPED.get(thread_id, {}).get(field, 0) + len(held.get(thread_id) or [])


def append_mark(thread_id: Optional[str], before: int,
                streams: Optional[Dict[str, int]] = None) -> None:
    """Note where a turn begins: ``before`` is how many turns its history held, ``streams`` the
    length of each loop thread of the conversation. Written to the log as a ``mark`` event, which
    measures the log's own lists when it is applied."""
    if not thread_id:
        return
    at = time.time()
    with _LOCK:
        mark = {"before": int(before), "turns": _absolute(thread_id, "turns", _STORE),
                "files": _absolute(thread_id, "files", _FILES),
                "actions": _absolute(thread_id, "actions", _ACTIONS),
                "streams": dict(streams or {}), "at": at}
        _MARKS.setdefault(thread_id, []).append(mark)
        _MARKS.move_to_end(thread_id)
        while len(_MARKS) > _max_threads():
            _MARKS.popitem(last=False)
    _log(thread_id, "mark", {"before": int(before), "at": at})


def get_marks(thread_id: Optional[str]) -> List[Dict[str, Any]]:
    """This process's marks for the conversation, oldest first."""
    if not thread_id:
        return []
    with _LOCK:
        return [dict(m) for m in _MARKS.get(thread_id) or []]


def truncate_to_mark(thread_id: Optional[str], keep: int) -> Optional[Dict[str, Any]]:
    """Cut this process's turns, files and actions back to where turn ``keep`` began, and drop
    that mark and every later one. Returns the mark, or None when there is none for ``keep``.
    Memory only: the log is cut by its own ``rewind`` event."""
    if not thread_id:
        return None
    with _LOCK:
        marks = _MARKS.get(thread_id) or []
        if not 0 <= keep < len(marks):
            return None
        mark = marks[keep]
        counts = _DROPPED.setdefault(thread_id, {})
        for field, held in (("turns", _STORE), ("files", _FILES), ("actions", _ACTIONS)):
            rows = held.get(thread_id)
            dropped = counts.get(field, 0)
            kept = mark[field] - dropped
            if rows is None:
                continue
            if kept < 0:
                # Entries a cap already dropped: none of what is held predates the mark.
                del rows[:]
                counts[field] = mark[field]
            else:
                del rows[kept:]
        del marks[keep:]
        return dict(mark)


def forget(thread_id: Optional[str]) -> None:
    """Drop this process's copy of a conversation, writing nothing: its log is the record."""
    if not thread_id:
        return
    with _LOCK:
        for held in (_STORE, _FILES, _ACTIONS, _MARKS):
            held.pop(thread_id, None)
        _DROPPED.pop(thread_id, None)


def reset_all() -> None:
    """Clear the entire session store (primarily for tests)."""
    with _LOCK:
        _STORE.clear()
        _FILES.clear()
        _ACTIONS.clear()
        _MARKS.clear()
        _DROPPED.clear()


__all__ = [
    "append_session_turn",
    "append_session_files",
    "append_session_actions",
    "append_mark",
    "get_marks",
    "truncate_to_mark",
    "forget",
    "get_session_actions",
    "build_session_memory_doc",
    "clear_session",
    "get_session_files",
    "get_session_history",
    "reset_all",
]
