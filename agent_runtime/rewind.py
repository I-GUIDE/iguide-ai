"""Rewinding a conversation to an earlier message, so the user can edit it (stage 183).

A request with ``rewindTo: k`` keeps the conversation's first ``k`` turns and drops the rest
before the turn runs: the agent then answers the edited message as turn ``k``, as if the dropped
turns had never happened. Everything the agent keeps per conversation is cut back together:

* the history it reads (the conversation document's ``chat_history``, or session memory),
* the files attached on the dropped turns, and the ledger of what their tools did,
* the single loop's own message history, which starts uncompacted.

Where each turn began is recorded when it begins (a *mark*): in this process, and, with the
conversation log on, as a ``mark`` event that measures the log's own lists when applied. A
rewind uses the log's marks when the log has the conversation, and this process's otherwise.

What is refused, with the reason, rather than half done:

* a turn of this conversation is still running;
* the turn runs on the peers, whose LangGraph checkpoints are not cut;
* the history cannot be read or cut where it is stored, or a gateway that holds it does not say it
  will cut it (one from before stage 340);
* the marks do not line up with the client's count, which happens for turns from before this
  stage, after a restart with the log off, or when the history and the marks disagree.

When the gateway holds the conversation (G3b), the agent still decides: it cuts its own stores and
the copy pushed into the turn, and the gateway, told so on the turn's stream, cuts its store (stage
340). A refused rewind leaves the gateway's store as it was.

The dropped turns' files leave the file store's lookups for the conversation (stage 183.1); their
records stay, so a printed download link still resolves. Left as they are, and said in the
architecture doc: the traces of dropped turns, and files that dropped turns wrote into the
conversation's sandbox workspace.
"""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_RUNNING: Dict[str, int] = {}


class RewindRefused(ValueError):
    """A rewind that cannot be done as asked. A ValueError, so the chat routes answer it as the
    caller's own request being invalid, with this message."""

    def __init__(self, message: str, reason: str) -> None:
        super().__init__(message)
        self.reason = reason


def parse(value: Any) -> Optional[int]:
    """The request's ``rewindTo``: None when absent, else a whole number of turns to keep."""
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("rewindTo must be a whole number of turns to keep")
    try:
        keep = int(value)
    except ValueError:
        raise ValueError("rewindTo must be a whole number of turns to keep") from None
    if keep < 0:
        raise ValueError("rewindTo must be 0 or more")
    return keep


@contextmanager
def turn_running(thread_id: Optional[str]) -> Iterator[int]:
    """Count a turn of this conversation as running; yields how many others already are."""
    if not thread_id:
        yield 0
        return
    with _LOCK:
        others = _RUNNING.get(thread_id, 0)
        _RUNNING[thread_id] = others + 1
    try:
        yield others
    finally:
        with _LOCK:
            left = _RUNNING.get(thread_id, 1) - 1
            if left > 0:
                _RUNNING[thread_id] = left
            else:
                _RUNNING.pop(thread_id, None)


def record_mark(thread_id: Optional[str], before: int) -> None:
    """Note where this turn begins. Never raises: a missing mark only refuses a later rewind."""
    if not thread_id:
        return
    try:
        from agent_runtime.code_loop import THREADS
        from agent_runtime.session_memory import append_mark

        append_mark(thread_id, before, THREADS.lengths(thread_id))
    except Exception:  # noqa: BLE001
        logger.warning("rewind: this turn's mark could not be recorded", exc_info=True)


def _marks(thread_id: str) -> tuple:
    """(marks, from_log): the log's when it has this conversation, else this process's."""
    from agent_runtime import conversation_log
    from agent_runtime.session_memory import get_marks

    found = conversation_log.view(thread_id)
    if found is not None and found.marks:
        return [dict(m) for m in found.marks], True
    return get_marks(thread_id), False


def rewind(thread_id: Optional[str], keep: int, *, others_running: int = 0,
           memory_id: Optional[str] = None, persistent: bool = False,
           pushed: Any = None, file_session: Optional[str] = None,
           attached: Any = ()) -> Dict[str, Any]:
    """Keep the conversation's first ``keep`` turns. Raises :class:`RewindRefused`."""
    if not thread_id:
        raise RewindRefused("There is no conversation to rewind: send its threadId.",
                            "no_conversation")
    if others_running:
        raise RewindRefused("A turn of this conversation is still running; stop it or wait for "
                            "it before editing an earlier message.", "turn_running")
    from agent_runtime import single_loop

    if not single_loop.selected():
        raise RewindRefused("Editing an earlier message needs the single loop; this turn runs on "
                            "the peers, whose history cannot be cut.", "peers_loop")
    if pushed is not None and pushed.load_error:
        raise RewindRefused("The conversation's history could not be rewound: "
                            f"{pushed.load_error}", "history_unavailable")
    if pushed is not None and pushed.rewind_to != keep:
        raise RewindRefused("This conversation's history is kept by the gateway, which cannot "
                            "rewind it yet.", "gateway_memory")
    marks, from_log = _marks(thread_id)
    if keep >= len(marks) or marks[keep].get("before") != keep:
        raise RewindRefused(
            f"This conversation's turns cannot be lined up for rewinding to message {keep + 1} "
            f"({len(marks)} recorded); earlier turns may predate editing, or the server "
            "restarted without its conversation log.", "not_recorded")
    mark = marks[keep]
    dropped_history = 0
    if persistent and memory_id and pushed is None:
        from rag_pipeline.memory_module import truncate_memory

        try:
            dropped_history = truncate_memory(memory_id, keep)
        except Exception as exc:  # noqa: BLE001 - nothing local is cut when this fails
            raise RewindRefused(f"The conversation's history could not be rewound: {exc}",
                                "history_unavailable") from exc
    from agent_runtime import conversation_log
    from agent_runtime.code_loop import THREADS
    from agent_runtime.session_memory import forget, get_session_files, truncate_to_mark

    files_before = get_session_files(thread_id)
    if from_log:
        if not conversation_log.append(thread_id, "rewind", {"keep": keep}):
            raise RewindRefused("The rewind could not be recorded in the conversation's log.",
                                "log_unwritable")
        # The log is the record; this process's copies would otherwise win where they hold more.
        forget(thread_id)
        THREADS.forget(thread_id)
    else:
        truncate_to_mark(thread_id, keep)
        THREADS.cut(thread_id, mark.get("streams") or {})
    if pushed is not None:
        # Last, so the gateway is told only of a rewind that was made.
        dropped_history = pushed.rewind()
    hidden = _hide_dropped_files(file_session, files_before, get_session_files(thread_id),
                                 mark.get("at"), attached)
    dropped_turns = len(marks) - keep
    logger.info("rewind: kept %d turn(s), dropped %d (history entries removed: %d; files hidden: %d; "
                "from %s)", keep, dropped_turns, dropped_history, hidden,
                "the log" if from_log else "memory")
    return {"kept": keep, "dropped": dropped_turns, "files": mark.get("files"), "files_hidden": hidden,
            "source": "log" if from_log else "memory"}


def _hide_dropped_files(file_session: Optional[str], before: List[str], after: List[str],
                        since: Any, attached: Any) -> int:
    """Leave the dropped turns' files out of the file store's lookups for this conversation (stage
    183.1): uploads attached only on dropped turns, and every file of the conversation written
    since the first dropped turn began. A file the edited message attaches again is kept. Never
    raises: the rewind has happened, and a file left listed is the lesser fault."""
    if not file_session:
        return 0
    try:
        from agent_runtime import file_store

        again = {str(f) for f in attached or () if f}
        dropped = (set(before) - set(after)) | set(file_store.session_files_since(file_session, float(since or 0)))
        dropped -= again
        file_store.hide_files(file_session, dropped)
        file_store.unhide_files(file_session, again)
        return len(dropped)
    except Exception:  # noqa: BLE001
        logger.warning("rewind: the dropped turns' files could not be hidden", exc_info=True)
        return 0


__all__: List[str] = ["RewindRefused", "parse", "turn_running", "record_mark", "rewind"]
