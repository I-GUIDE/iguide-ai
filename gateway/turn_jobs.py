"""A streamed turn that its page can leave and come back to (stage 361).

A turn used to live in the response that streamed it, so closing the tab ended it. A request that names a
``turnKey``, an id its page made, is a job instead: it runs to its end on a thread of its own, its events go to
a numbered log, and a response only reads that log, from any point. Both servers that stream turns use this
module, the agent (``api/server.py``) and, behind the gateway, the front, which keeps the key to itself. A
request without a key is streamed as before, and its turn ends when its client goes away.

There is one log for each turn, ``<file store>/turn_streams/<key>.sse``. Its first line says whose turn it is.
Then come the stream's events as they were sent, each with its number (``id: 7``), and the comment ``: end``. A
response sends the same, so a page that got no ``: end`` lost its connection, and comes back for the rest. The
process that runs a turn holds a lock on its log, so a log without an end that nobody holds was cut by a restart,
and whoever reads it is told. Logs are kept for ``KEEP_S``, and go with their conversation (``forget``).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from contextlib import closing
from contextvars import copy_context
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Union

from flask import Blueprint, Response, jsonify, request

from agent_runtime import identity
from gateway import signin
from gateway.request_contract import _coalesce, _sse_event

try:  # POSIX only; elsewhere a turn that another process runs reads as cut
    import fcntl
except ImportError:  # pragma: no cover - not exercised on the deployment
    fcntl = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

FIELDS = ("turnKey", "turn_key")
KEEP_S = 7 * 24 * 3600
KEEPALIVE_S = 15.0       # a comment this often while a turn says nothing, or a proxy ends the response
POLL_S = 0.5             # how often a log that another process writes is looked at
# A response that waits for a turn holds one of the server's threads. One reader more gets what is there, and
# its page comes back.
MAX_READERS = 40
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}

_KEY = re.compile(r"[A-Za-z0-9_-]{16,64}")
_END = b": end"
_CUT = {"error": "The server restarted before this answer was complete. Ask again to get the answer.",
        "code": "turn_cut", "retryable": True}
_BROKEN = {"error": "The connection to the agent was lost before this answer was complete. Ask again to get "
                    "the answer.", "code": "turn_cut", "retryable": True}
_NOT_FOUND = {"error": "No such turn.", "reason": "no_such_turn"}

_RUNNING: Dict[str, "Job"] = {}
_READERS = threading.BoundedSemaphore(MAX_READERS)
_last_prune = 0.0


def _dir() -> Path:
    from agent_runtime.file_store import storage_root

    return Path(storage_root()) / "turn_streams"


def key_in(data: Mapping[str, Any]) -> Optional[str]:
    """The key a chat request names, or None. ``ValueError`` for one that cannot name a turn."""
    key = _coalesce(*(data.get(name) for name in FIELDS))
    if key is not None and not (isinstance(key, str) and _KEY.fullmatch(key)):
        raise ValueError("turnKey must be 16 to 64 letters, digits, '-' or '_', new for each turn")
    return key


def _take_whole(buf: bytearray, chunk: Union[str, bytes]) -> List[bytes]:
    """Add ``chunk`` to ``buf``, and take out the whole blocks (events and comments) it then begins with."""
    start = max(0, len(buf) - 1)
    buf += chunk.encode() if isinstance(chunk, str) else chunk
    end = buf.rfind(b"\n\n", start)
    if end < 0:
        return []
    whole = bytes(buf[:end])
    del buf[:end + 2]
    return whole.split(b"\n\n")


class Job:
    """One turn's log, as the process that runs the turn holds it."""

    def __init__(self, key: str, log: Any) -> None:
        self.key, self.log = key, log
        self.events = 0
        self.size = log.tell()
        self.began = False
        self.changed = threading.Condition()

    def run(self, stream: Callable[[], Iterable[Union[str, bytes]]]) -> None:
        """Run the turn, whose events ``stream`` yields, to its end, whoever is reading."""
        self.began = True
        threading.Thread(target=copy_context().run, args=(self._work, stream), name="turn", daemon=True).start()

    def drop(self) -> None:
        """Give the key back: the turn never began. Nothing to do once it has."""
        if not self.began:
            _path(self.key).unlink(missing_ok=True)
            self._close()

    def wait(self, read: int) -> None:
        """Until there is more than ``read`` bytes, or a while has passed."""
        with self.changed:
            self.changed.wait_for(lambda: self.size > read or self.log.closed, KEEPALIVE_S)

    def _work(self, stream: Callable[[], Iterable[Union[str, bytes]]]) -> None:
        buf = bytearray()
        try:
            with closing(iter(stream())) as chunks:
                for chunk in chunks:
                    self._write(_take_whole(buf, chunk))
        except Exception:  # noqa: BLE001 - said in the log, where the reader is
            logger.exception("turn %s ended early", self.key[:8])
            self._write([_sse_event("error", _BROKEN).strip().encode()])
        finally:
            self._close(_END + b"\n\n")

    def _write(self, blocks: List[bytes]) -> None:
        for block in blocks:
            if block.startswith(b":"):
                continue                # a keepalive: whoever reads the log sends its own
            self.events += 1
            self.log.write(b"id: %d\n%b\n\n" % (self.events, block))
        self.log.flush()
        with self.changed:
            self.size = self.log.tell()
            self.changed.notify_all()

    def _close(self, last: bytes = b"") -> None:
        try:
            self.log.write(last)
            self.log.flush()
        finally:
            with self.changed:
                _RUNNING.pop(self.key, None)
                self.changed.notify_all()
                self.log.close()        # the lock goes with it


def _path(key: str) -> Path:
    return _dir() / f"{key}.sse"


def claim(key: str, user: Any, data: Mapping[str, Any]) -> Optional[Job]:
    """The log of a new turn, or None when this key has a turn already. Taken before anything is done for the
    turn, so a request that is sent twice cannot start two."""
    _dir().mkdir(parents=True, exist_ok=True)
    _prune()
    try:
        log = open(_path(key), "xb")
    except FileExistsError:
        return None
    if fcntl is not None:
        fcntl.flock(log, fcntl.LOCK_EX)
    # Until this line is there, the log is nobody's, and nobody can read it.
    log.write(b": " + json.dumps({"owner": getattr(user, "id", None), "thread": _thread(data)}).encode() + b"\n\n")
    log.flush()
    job = _RUNNING[key] = Job(key, log)
    return job


def begun(data: Mapping[str, Any], user: Any) -> bool:
    """Whether a chat request names a turn of the caller's that has begun already."""
    key = key_in(data)
    return key is not None and _is_theirs(key, user)


def respond(data: Mapping[str, Any], user: Any, stream: Callable[[], Iterable[Union[str, bytes]]]) -> Optional[Response]:
    """The answer to a chat request that names a key: its turn, started now unless it has been already. None
    for a request without a key."""
    key = key_in(data)
    if key is None:
        return None
    job = claim(key, user, data)
    if job is not None:
        job.run(stream)
    return reading(key, user)


def reading(key: str, user: Any, after: int = 0) -> Any:
    """The turn's events after number ``after``, as they come. A turn that is not the caller's is not there."""
    if not _is_theirs(key, user):
        return jsonify(_NOT_FOUND), 404
    return Response(_events(key, after), mimetype="text/event-stream", headers=SSE_HEADERS)


def _events(key: str, after: int) -> Iterator[bytes]:
    may_wait = _READERS.acquire(blocking=False)
    try:
        with open(_path(key), "rb") as log:
            buf, sent = bytearray(), time.monotonic()
            while True:
                # Asked before the read, so that everything a turn wrote before it ended is read.
                job = _RUNNING.get(key)
                runs = job is not None or _held(log)
                more = log.read(1 << 20)
                blocks = _take_whole(buf, more)
                ended = _END in blocks
                new = [b + b"\n\n" for b in blocks if b == _END or b.startswith(b"id: ") and _number(b) > after]
                if new:
                    yield b"".join(new)
                    sent = time.monotonic()
                if ended:
                    return
                if more:
                    continue
                if not runs:
                    yield _sse_event("error", _CUT).encode() + _END + b"\n\n"
                    return
                if not may_wait:
                    return
                if job is not None:
                    job.wait(log.tell())
                else:
                    time.sleep(POLL_S)
                if time.monotonic() - sent >= KEEPALIVE_S:
                    yield b": keepalive\n\n"
                    sent = time.monotonic()
    finally:
        if may_wait:
            _READERS.release()


def _number(block: bytes) -> int:
    return int(block[4:block.index(b"\n")])


def _held(log: Any) -> bool:
    """Whether some process is still running the turn that ``log`` belongs to."""
    if fcntl is None:
        return False
    try:
        fcntl.flock(log, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    fcntl.flock(log, fcntl.LOCK_UN)
    return False


def _thread(data: Mapping[str, Any]) -> Optional[str]:
    thread = _coalesce(data.get("threadId"), data.get("thread_id"), data.get("memoryId"), data.get("memory_id"))
    return None if thread is None else str(thread).strip()


def _head(path: Path) -> Optional[Dict[str, Any]]:
    """Whose turn a log holds, and in which conversation. None when there is no such log."""
    try:
        with open(path, "rb") as log:
            return json.loads(log.readline()[2:])
    except (OSError, ValueError):
        return None


def _is_theirs(key: str, user: Any) -> bool:
    head = _head(_path(key)) if _KEY.fullmatch(key) else None
    return head is not None and head.get("owner") == getattr(user, "id", None)


def state(key: str) -> str:
    """``running``, ``ended``, or ``cut`` by a restart."""
    with open(_path(key), "rb") as log:
        # Asked before the read. A turn whose end is written has ended for whoever reads it, a moment before
        # its thread lets go of the log.
        runs = key in _RUNNING or _held(log)
        log.seek(0, 2)
        log.seek(max(0, log.tell() - len(_END) - 2))
        return "ended" if log.read() == _END + b"\n\n" else "running" if runs else "cut"


def forget(user: Any, thread_id: Any) -> None:
    """Delete the logs of a conversation that its owner deleted."""
    want = {"owner": getattr(user, "id", None), "thread": str(thread_id)}
    for path in _dir().glob("*.sse"):
        if _head(path) == want:
            _remove(path)


def _prune() -> None:
    global _last_prune
    if time.time() - _last_prune < 3600:
        return
    _last_prune = time.time()
    for path in _dir().glob("*.sse"):
        try:
            if path.stat().st_mtime < time.time() - KEEP_S:
                _remove(path)
        except OSError:
            continue


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except OSError as exc:
        logger.warning("turn log %s was not deleted: %s", path.name, exc)


def _caller() -> Any:
    """``(user, refusal)``, asked as the chat route asks: who it is, then the key."""
    try:
        user = signin._require_user()
    except identity.IdentityError as exc:
        return None, signin._identity_error_response(exc)
    try:
        signin._require_agent_chat_api_key(user)
    except PermissionError as exc:
        return None, (jsonify({"error": str(exc)}), 403)
    except RuntimeError:
        return None, (jsonify({"error": "Server misconfiguration: API key not set"}), 500)
    return user, None


def make_blueprint() -> Blueprint:
    bp = Blueprint("turn_jobs", __name__)

    @bp.route("/agent/chat/turns/<key>/events", methods=["GET"])
    def turn_events(key: str):
        """Go on reading a turn that was begun earlier.

        This is the stream that `POST /agent/chat/stream` began for a request with a `turnKey`: first the events
        that there are after the one numbered `after`, then those that follow until the turn ends. The comment
        `: end` comes last. Without it the connection was cut on the way, so ask again, from the last number that
        arrived. A turn is kept for seven days, or until its conversation is deleted.
        ---
        tags:
          - Agent Chat
        produces:
          - text/event-stream
        parameters:
          - in: path
            name: key
            type: string
            required: true
            description: The request's `turnKey`.
          - in: query
            name: after
            type: integer
            description: The number (`id`) of the last event that the client has. Without it, all of them come.
        responses:
          200:
            description: The turn's events, each with its number.
          404:
            description: The caller has no such turn (`no_such_turn`).
        """
        user, refusal = _caller()
        return refusal or reading(key, user, request.args.get("after", 0, type=int))

    @bp.route("/agent/chat/turns", methods=["GET"])
    def turn_states():
        """Say which of the caller's turns run and which have ended.
        ---
        tags:
          - Agent Chat
        parameters:
          - in: query
            name: keys
            type: string
            required: true
            description: The `turnKey`s to ask about, at most 50, separated by commas.
        responses:
          200:
            description: >-
              `{turns: {<key>: state}}`, where a state is `running`, `ended`, or `cut` by a restart of the
              server. A key that names no turn of the caller's is left out.
        """
        user, refusal = _caller()
        if refusal:
            return refusal
        keys = (request.args.get("keys") or "").split(",")[:50]
        return jsonify({"turns": {k: state(k) for k in keys if _is_theirs(k, user)}})

    return bp


__all__ = ["FIELDS", "Job", "begun", "claim", "forget", "key_in", "make_blueprint", "reading", "respond", "state"]
