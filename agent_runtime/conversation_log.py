"""One conversation's durable record: an append-only log on disk, and the views derived from it
(plugin-system-plan.md, "A small core, and everything else a plugin", step 2; architecture
stage 135).

**Why.** What a conversation needs to continue lived in this process's memory: the loop's working
history (``code_loop.THREADS``), its compaction and the pointers to long results it saved, and
the session's turns, attached files and ledger (``session_memory``). A restart lost all of it, so
the next turn started from nothing but the question, and only a worker that had served the earlier
turns could serve the next one. An agent per user makes that the normal case: an idle agent is
stopped, and the conversation has to be there when another one starts.

**What it is.** One JSON-lines file per conversation under ``<file store>/conversation_log/``,
named by a digest of the conversation's thread id. That id is already scoped to its signed-in
owner (``thread_scope``), so a log is reachable only through an id its owner's turn was handed.
Each line is one event:

=============  ===========================================================================
``messages``   Messages appended to one loop thread's history (its ``stream``), whole.
``reset``      A stream's history replaced, when what is stored is not a prefix of it.
``compaction`` A stream's compaction as it now stands (stage 103): what is sent in place of
               the record. The record itself is never rewritten.
``spill``      A long tool result saved to a file, so every later request points at the same
               file (the request text must not change between turns).
``turn``       One finished turn of the conversation: the question and the answer.
``files``      File ids attached to the conversation.
``actions``    Ledger rows: what the turn's tools did.
``cleared``    The session's turns, files and ledger dropped.
=============  ===========================================================================

Nothing is edited in place. The stores that held this state now write through to the log and read
it back when they do not have it, so the model is sent the same history after a restart as it
would have been without one.

**Off unless ``AGENT_CONVERSATION_LOG=1``.** With it unset nothing is written and nothing is read.

**It never costs a turn.** A log that cannot be written or read is a warning, and the turn goes on
from memory as it did before. A last line cut short by a kill is ignored.

**What it does not cover.** A turn that is killed part-way: a run's messages are written when the
run ends, including one ended by Stop or a model failure, but not one ended by the process dying.
The peers' LangGraph checkpoints are not in it either; it serves the loop engine (the single loop,
the code peer's own loop and subagents).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

ENV = "AGENT_CONVERSATION_LOG"
TTL_ENV = "AGENT_CONVERSATION_LOG_TTL_DAYS"
DEFAULT_TTL_DAYS = 30
DIRECTORY = "conversation_log"
VERSION = 1
SEPARATOR = "::"          # executor_factory.child_thread_id: "<conversation>::<label>"
#: How many conversations are kept in memory beside their logs. A long one takes 5 MB there and is read again in
#: 10 ms, so this is for the turns under way, not for everybody who asked something since the last restart (stage 395).
KEPT_IN_MEMORY = 20
_SWEEP_EVERY_S = 3600


def enabled() -> bool:
    return (os.getenv(ENV) or "").strip().lower() in ("1", "true", "yes", "on")


def ttl_days() -> int:
    try:
        return max(0, int(os.getenv(TTL_ENV) or DEFAULT_TTL_DAYS))
    except ValueError:
        return DEFAULT_TTL_DAYS


def split(key: Optional[str]) -> Tuple[str, str]:
    """A loop thread's key as ``(conversation, stream)``. ``"abc::single"`` is the stream
    ``single`` of conversation ``abc``; a key with no label is the conversation itself."""
    key = str(key or "")
    if SEPARATOR not in key:
        return key, ""
    conversation, _, stream = key.rpartition(SEPARATOR)
    return conversation, stream


def _root() -> Path:
    from agent_runtime.file_store import storage_root

    return storage_root() / DIRECTORY


def path_for(conversation: str) -> Path:
    return _root() / f"{hashlib.sha256(conversation.encode('utf-8')).hexdigest()[:40]}.jsonl"


# --- the views ----------------------------------------------------------------------------------

@dataclass
class StreamView:
    """One loop thread, derived: its messages, its compaction, and its saved long results."""
    messages: List[Any] = field(default_factory=list)
    compaction: Optional[Dict[str, Any]] = None
    spills: Dict[str, Dict[str, str]] = field(default_factory=dict)


@dataclass
class View:
    """A conversation, derived from its log up to ``offset`` bytes."""
    streams: Dict[str, StreamView] = field(default_factory=dict)
    turns: List[Dict[str, Any]] = field(default_factory=list)
    files: List[str] = field(default_factory=list)
    actions: List[Dict[str, Any]] = field(default_factory=list)
    # Where each turn began (stage 183): the lengths of the lists above and of each stream when
    # its ``mark`` event was applied, plus ``before``, the turns its history held. A ``rewind``
    # cuts everything back to one of them.
    marks: List[Dict[str, Any]] = field(default_factory=list)
    offset: int = 0
    events: int = 0

    def stream(self, name: str) -> StreamView:
        found = self.streams.get(name)
        if found is None:
            found = self.streams[name] = StreamView()
        return found


def _to_messages(rows: Any) -> List[Any]:
    from langchain_core.messages import messages_from_dict

    return list(messages_from_dict([r for r in (rows or []) if isinstance(r, dict)]))


def _apply(view: View, event: Dict[str, Any]) -> None:
    kind = event.get("kind")
    stream = str(event.get("stream") or "")
    if kind == "messages":
        view.stream(stream).messages.extend(_to_messages(event.get("messages")))
    elif kind == "reset":
        view.stream(stream).messages = _to_messages(event.get("messages"))
    elif kind == "compaction":
        view.stream(stream).compaction = {
            "replaced": dict(event.get("replaced") or {}), "elided": list(event.get("elided") or []),
            "digest": str(event.get("digest") or ""), "events": int(event.get("events") or 0)}
    elif kind == "spill":
        cid = str(event.get("call_id") or "")
        if cid and event.get("file_id"):
            view.stream(stream).spills[cid] = {"file_id": str(event["file_id"]),
                                               "filename": str(event.get("filename") or "")}
    elif kind == "turn":
        view.turns.append({"userQuery": str(event.get("userQuery") or ""),
                           "answer": str(event.get("answer") or "")})
    elif kind == "files":
        for f in event.get("ids") or []:
            if str(f) not in view.files:
                view.files.append(str(f))
    elif kind == "actions":
        view.actions.extend(dict(r) for r in (event.get("rows") or []) if isinstance(r, dict))
    elif kind == "mark":
        view.marks.append({"before": int(event.get("before") or 0), "turns": len(view.turns),
                           "files": len(view.files), "actions": len(view.actions),
                           "streams": {name: len(s.messages) for name, s in view.streams.items()},
                           "at": float(event.get("at") or 0)})
    elif kind == "rewind":
        keep = int(event.get("keep") if event.get("keep") is not None else -1)
        if 0 <= keep < len(view.marks):
            mark = view.marks[keep]
            del view.turns[mark["turns"]:], view.files[mark["files"]:]
            del view.actions[mark["actions"]:], view.marks[keep:]
            for name, found in view.streams.items():
                del found.messages[mark["streams"].get(name, 0):]
                # A compaction names messages and folds turns; after a cut it may name ones that
                # are gone, so the stream starts uncompacted and compacts again when it must.
                found.compaction = None
    elif kind == "cleared":
        view.turns, view.files, view.actions, view.marks = [], [], [], []
    # An unknown kind is a later version's: skipped, never an error.


_LOCK = threading.RLock()
_VIEWS: "OrderedDict[str, View]" = OrderedDict()
_last_sweep = 0.0


def _catch_up(path: Path, view: View) -> None:
    """Apply the events written since ``view.offset``. Only whole lines count: a line still being
    written, or cut short by a kill, is left for the next read (or for ever)."""
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return
    if size < view.offset:                       # replaced by a shorter file: start over
        fresh = View()
        view.__dict__.update(fresh.__dict__)
    if size == view.offset:
        return
    with path.open("rb") as fh:
        fh.seek(view.offset)
        data = fh.read()
    end = data.rfind(b"\n")
    if end == -1:
        return
    for raw in data[:end].split(b"\n"):
        if not raw.strip():
            continue
        try:
            event = json.loads(raw)
        except ValueError:
            logger.warning("conversation log %s: an unreadable line was skipped", path.name)
            continue
        if isinstance(event, dict):
            try:
                _apply(view, event)
                view.events += 1
            except Exception:  # noqa: BLE001 - one bad event must not lose the rest
                logger.warning("conversation log %s: an event could not be applied", path.name,
                               exc_info=True)
    view.offset += end + 1


def view(conversation: Optional[str]) -> Optional[View]:
    """The conversation as its log has it now, or None when the log is off, the conversation has
    none, or it cannot be read. Read incrementally: a call costs one ``stat`` when nothing was
    written since the last."""
    if not conversation or not enabled():
        return None
    try:
        path = path_for(conversation)
        with _LOCK:
            cached = _VIEWS.get(conversation)
            if cached is None:
                if not path.exists():
                    return None
                cached = _VIEWS[conversation] = View()
            _VIEWS.move_to_end(conversation)
            while len(_VIEWS) > KEPT_IN_MEMORY:
                _VIEWS.popitem(last=False)
            _catch_up(path, cached)
            return cached
    except Exception:  # noqa: BLE001 - an unreadable log is "no log": the turn goes on from memory
        logger.warning("conversation log: could not be read; continuing from memory", exc_info=True)
        return None


def append(conversation: Optional[str], kind: str, data: Optional[Dict[str, Any]] = None, *,
           stream: str = "") -> bool:
    """Write one event. True when it was written; never raises."""
    if not conversation or not enabled():
        return False
    try:
        event = {"v": VERSION, "ts": round(time.time(), 3), "kind": kind,
                 **({"stream": stream} if stream else {}), **(data or {})}
        line = (json.dumps(event, ensure_ascii=False, default=str) + "\n").encode("utf-8")
        path = path_for(conversation)
        with _LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            # One write of one whole line to a file opened for append: two processes appending
            # to the same conversation interleave whole events, never bytes.
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, line)
            finally:
                os.close(fd)
        _maybe_sweep()
        return True
    except Exception:  # noqa: BLE001 - the log must never cost the turn it records
        logger.warning("conversation log: an event could not be written (%s)", kind, exc_info=True)
        return False


def delete(conversation: Optional[str]) -> bool:
    """Remove a conversation's log (its owner deleted the conversation)."""
    if not conversation:
        return False
    with _LOCK:
        _VIEWS.pop(conversation, None)
        try:
            path_for(conversation).unlink()
            return True
        except FileNotFoundError:
            return False
        except OSError:
            logger.warning("conversation log: could not be deleted", exc_info=True)
            return False


def sweep(now: Optional[float] = None) -> int:
    """Delete logs not written to for ``AGENT_CONVERSATION_LOG_TTL_DAYS`` (default 30; 0 keeps
    them for ever). Returns how many went."""
    days = ttl_days()
    if days <= 0:
        return 0
    cutoff = (now if now is not None else time.time()) - days * 86400
    gone = 0
    try:
        for path in _root().glob("*.jsonl"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    gone += 1
            except OSError:
                continue
    except OSError:
        return gone
    if gone:
        logger.info("conversation log: %d log(s) older than %d days removed", gone, days)
    return gone


def _maybe_sweep() -> None:
    global _last_sweep
    now = time.time()
    if now - _last_sweep < _SWEEP_EVERY_S:
        return
    _last_sweep = now
    sweep(now)


def forget_cache() -> None:
    """Drop every derived view, as a restart does. The logs stay."""
    with _LOCK:
        _VIEWS.clear()


# --- a loop thread's history ---------------------------------------------------------------------

def _ids(messages: Sequence[Any]) -> List[Any]:
    return [getattr(m, "id", None) for m in messages]


def stream_messages(key: Optional[str]) -> Optional[List[Any]]:
    """A loop thread's stored history, or None when the log has none for it."""
    conversation, stream = split(key)
    found = view(conversation)
    if found is None or stream not in found.streams or not found.streams[stream].messages:
        return None
    return list(found.streams[stream].messages)


def save_messages(key: Optional[str], messages: Sequence[Any]) -> None:
    """Record a loop thread's history as it now stands: the messages added since the log's copy,
    or all of it when the log's copy is not its beginning."""
    conversation, stream = split(key)
    if not conversation or not enabled():
        return
    try:
        from langchain_core.messages import messages_to_dict

        found = view(conversation)
        known = found.streams[stream].messages if found and stream in found.streams else []
        have, want = _ids(known), _ids(messages)
        if None not in want and want[:len(have)] == have:
            fresh = list(messages[len(have):])
            if fresh:
                append(conversation, "messages", {"messages": messages_to_dict(fresh)}, stream=stream)
            return
        append(conversation, "reset", {"messages": messages_to_dict(list(messages))}, stream=stream)
    except Exception:  # noqa: BLE001
        logger.warning("conversation log: a history could not be recorded", exc_info=True)


def stream_compaction(key: Optional[str]) -> Optional[Dict[str, Any]]:
    conversation, stream = split(key)
    found = view(conversation)
    if found is None or stream not in found.streams:
        return None
    return found.streams[stream].compaction


def save_compaction(key: Optional[str], *, replaced: Dict[str, str], elided: List[str],
                    digest: str, events: int) -> None:
    conversation, stream = split(key)
    append(conversation, "compaction", {"replaced": dict(replaced), "elided": list(elided),
                                        "digest": digest, "events": int(events)}, stream=stream)


def stream_spill(key: Optional[str], call_id: str) -> Optional[Dict[str, str]]:
    conversation, stream = split(key)
    found = view(conversation)
    if found is None or stream not in found.streams:
        return None
    saved = found.streams[stream].spills.get(str(call_id))
    return dict(saved) if saved else None


def save_spill(key: Optional[str], call_id: str, saved: Dict[str, str]) -> None:
    conversation, stream = split(key)
    append(conversation, "spill", {"call_id": str(call_id), "file_id": saved.get("file_id"),
                                   "filename": saved.get("filename")}, stream=stream)


__all__ = ["ENV", "KEPT_IN_MEMORY", "TTL_ENV", "StreamView", "View", "append", "delete", "enabled", "forget_cache",
           "path_for", "save_compaction", "save_messages", "save_spill", "split",
           "stream_compaction", "stream_messages", "stream_spill", "sweep", "view"]
