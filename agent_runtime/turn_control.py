"""Stopping a turn on the server, not just in the browser.

The map UI's Stop used to abort the browser's fetch and nothing else: the worker thread kept
going, the sandbox container kept computing for up to its whole time limit, and the model calls
after it were still made and charged. This module gives each streamed turn a handle the client
can cancel by id, and the places that do slow work a way to notice.

Four ways a cancellation takes effect:

* **between steps** — the streaming callback handler calls :func:`raise_if_cancelled` at every
  model call and tool start, which raises :class:`TurnCancelled`;
* **inside a model call** — :func:`until_stopped` waits for the provider on a helper thread and
  raises as soon as Stop is pressed;
* **inside a code run** — the sandbox's supervision loop polls :func:`cancel_requested` and
  kills the container (code_execution._supervise), and a cell or a command on a kernel is
  interrupted (``plugins/packages/notebook/protocol.py``);
* **inside any other tool** — ``tool_limits`` waits for each call on a helper thread too, and the
  turn ends without one that is still running (stage 382).

:class:`TurnCancelled` derives from ``BaseException`` on purpose: the tool node, the callback
manager and the supervisor's containment wrappers all catch ``Exception`` and turn it into a
recoverable observation, which for a cancellation would mean the agent carries on and tries
something else. The two supervisor wrappers that catch ``BaseException`` re-raise it by name.

**A turn has a place** (stage 361). At most ``AGENT_MAX_TURNS`` turns work at once, and at most
``AGENT_MAX_TURNS_PER_USER`` of one signed-in user. The others wait in order
(:func:`wait_for_place`), and :func:`end` gives a place back. A handle that never asked for one,
as an admin run's, is not counted. A tool that a stopped turn left running keeps one until it ends
(:func:`leave_behind`).
"""

from __future__ import annotations

import os
import queue
import threading
import time
import uuid
from contextlib import closing, contextmanager, nullcontext
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field
from typing import Any, ContextManager, Dict, Generator, Iterator, Optional, Tuple


class TurnCancelled(BaseException):
    """The person who started this turn stopped it."""


class TooManyTurns(RuntimeError):
    """So many turns are waiting for a place that this one is not taken on."""


@dataclass
class TurnHandle:
    id: str
    owner: Optional[str]
    started: float = field(default_factory=time.monotonic)
    event: threading.Event = field(default_factory=threading.Event)
    reason: Optional[str] = None
    place: Optional[str] = None     # "waiting" for one, "working" in one, or "left" in one

    @property
    def cancelled(self) -> bool:
        return self.event.is_set()

    @property
    def has_place(self) -> bool:
        return self.place == "working" or (
            self.place == "left" and time.monotonic() - self.started < LEFT_S)


_TURNS: Dict[str, TurnHandle] = {}
_LOCK = threading.Lock()
_CHANGED = threading.Condition(_LOCK)     # a turn ended, was stopped, or took a place
_CURRENT: ContextVar[Optional[TurnHandle]] = ContextVar("agent_turn_handle", default=None)
# For each tool call that this context runs in: set once its turn has gone on without it.
GONE_ON: ContextVar[Tuple[threading.Event, ...]] = ContextVar("agent_gone_on", default=())
# A turn left in the table by a crashed worker must not hold memory forever.
_MAX_AGE_S = 6 * 3600
# How often a call waited for by until_stopped looks at Stop.
POLL_S = 0.2
# How often a turn that waits for a place says so, and how many may wait.
WAIT_S = 10.0
MAX_WAITING = 32
# How long a button waits for a place.
PATIENCE_S = 20.0
# How long work that nobody waits for any more is counted. A call that never returns would
# otherwise take a place, or its tool (``tool_limits``), from everybody until the next restart.
LEFT_S = 900.0
# What a run that was ended by Stop says of itself.
STOPPED = "stopped: the person who asked stopped this turn"


def begin(owner: Optional[str]) -> TurnHandle:
    """Register a new turn. ``owner`` is who may cancel it (None: any caller of this process)."""
    handle = TurnHandle(id=uuid.uuid4().hex, owner=owner)
    now = time.monotonic()
    with _LOCK:
        for key in [k for k, h in _TURNS.items() if now - h.started > _MAX_AGE_S]:
            _TURNS.pop(key, None)
        _TURNS[handle.id] = handle
    return handle


def end(handle: Optional[TurnHandle]) -> None:
    if handle is None:
        return
    with _CHANGED:
        _TURNS.pop(handle.id, None)
        _CHANGED.notify_all()


def _limits() -> Tuple[int, int]:
    """How many turns may work at once, and how many of one user's. 0 is no limit."""
    def number(name: str, default: int) -> int:
        try:
            return max(0, int(os.getenv(name) or default))
        except ValueError:
            return default

    return number("AGENT_MAX_TURNS", 8), number("AGENT_MAX_TURNS_PER_USER", 3)


def _has_room(owner: Optional[str]) -> bool:
    each = _limits()[1]
    return not (each and owner) or sum(h.has_place and h.owner == owner for h in _TURNS.values()) < each


def _is_next(handle: TurnHandle) -> bool:
    """Whether a place is free, and *handle* is the first in line whose user has room for a turn."""
    most = _limits()[0]
    if most and sum(h.has_place for h in _TURNS.values()) >= most:
        return False
    return handle is next((h for h in _TURNS.values() if h.place == "waiting" and _has_room(h.owner)), None)


def wait_for_place(handle: TurnHandle) -> Iterator[str]:
    """Return once *handle*'s turn has a place. Until then, yield why it waits, every ``WAIT_S``.
    Raises :class:`TurnCancelled` when it is stopped, and :class:`TooManyTurns` for a full line."""
    with _CHANGED:
        if sum(h.place == "waiting" for h in _TURNS.values()) >= MAX_WAITING:
            raise TooManyTurns("The agent is busy: too many questions are waiting for a free place. "
                               "Try again in a few minutes.")
        handle.place = "waiting"
    timeout = 0.0
    while True:
        with _CHANGED:
            if _CHANGED.wait_for(lambda: handle.cancelled or _is_next(handle), timeout):
                if handle.cancelled:
                    raise TurnCancelled(handle.reason or "stopped by the user")
                handle.place = "working"
                _CHANGED.notify_all()       # there may be room for the next one too
                return
            before = [h for h in _TURNS.values() if h.place == "waiting"].index(handle)
            left = any(h.place == "left" and h.has_place and h.owner == handle.owner for h in _TURNS.values())
            why = ("Waiting for a free place" + (f", {before} before you" if before else "")
                   if _has_room(handle.owner) else "Waiting for a step that you stopped to end" if left
                   else "Waiting for one of your other conversations to finish")
        yield why
        timeout = WAIT_S


def leave_behind() -> Optional[TurnHandle]:
    """A place for work that this turn started and cannot end, as a tool that waits for a service.
    The turn gives back its own when it ends; :func:`end` gives back this one, once the work has
    ended. None for a turn that has no place."""
    turn = _CURRENT.get()
    if turn is None or not turn.has_place:
        return None
    left = TurnHandle(id=uuid.uuid4().hex, owner=turn.owner, place="left")
    with _LOCK:
        _TURNS[left.id] = left
    return left


@contextmanager
def in_place(owner: Optional[str], patience_s: float = float("inf")) -> Iterator[None]:
    """Work for a user that is no streamed turn: wait for a place, and give it back. Whoever waits for it at a
    button waits ``patience_s`` and is then told why (:class:`TooManyTurns`)."""
    handle = begin(owner)
    late = time.monotonic() + patience_s
    try:
        for why in wait_for_place(handle):
            if time.monotonic() >= late:
                raise TooManyTurns(f"The agent is busy ({why[0].lower()}{why[1:]}). Try again in a minute.")
        yield
    finally:
        end(handle)


def in_own_place(owner: Optional[str]) -> ContextManager[None]:
    """:func:`in_place` for what a request starts by itself, as a button does. Work inside a turn has the turn's."""
    turn = _CURRENT.get()
    return nullcontext() if turn is not None and turn.has_place else in_place(owner, PATIENCE_S)


@contextmanager
def bound(handle: Optional[TurnHandle]) -> Iterator[None]:
    """Make *handle* the current turn for this context (the worker thread)."""
    token = _CURRENT.set(handle)
    try:
        yield
    finally:
        _CURRENT.reset(token)


def current() -> Optional[TurnHandle]:
    return _CURRENT.get()


def cancel_requested() -> bool:
    handle = _CURRENT.get()
    return bool(handle is not None and handle.cancelled)


def raise_if_cancelled() -> None:
    """End work that nobody waits for any more: its turn was stopped, or its tool call given up on."""
    handle = _CURRENT.get()
    if handle is not None and handle.cancelled:
        raise TurnCancelled(handle.reason or "stopped by the user")
    if gone_on():
        raise TurnCancelled("the turn went on without this call")


def gone_on() -> bool:
    """Whether the turn has gone on without the tool call that this context runs (``tool_limits``).
    What such a call still has to say is not sent to the page, which has told that it failed."""
    return any(event.is_set() for event in GONE_ON.get())


def until_stopped(source: Generator[Any, None, None]) -> Iterator[Any]:
    """Yield from *source*, and raise :class:`TurnCancelled` as soon as this turn is stopped, even
    while the next item is still awaited (stage 337).

    A blocked read cannot be interrupted from another thread, so *source* is read on a helper
    thread, with this context, and this thread waits. Once the turn is stopped, or the caller
    has left, the helper closes *source* at its next item, which ends a streamed model reply at
    the provider. One that sends nothing is left to its own time limit. Outside a turn this is
    *source* itself, on the calling thread.
    """
    if _CURRENT.get() is None:
        yield from source
        return
    raise_if_cancelled()
    items: "queue.Queue[tuple]" = queue.Queue()
    left = threading.Event()

    def read() -> None:
        try:
            with closing(source):
                for item in source:
                    if left.is_set():
                        return
                    items.put(("item", item))
            items.put(("end", None))
        except BaseException as exc:  # noqa: BLE001 - raised in the waiting thread
            items.put(("error", exc))

    threading.Thread(target=copy_context().run, args=(read,), name="model-call",
                     daemon=True).start()
    try:
        while True:
            try:
                kind, value = items.get(timeout=POLL_S)
            except queue.Empty:
                kind, value = "waiting", None
            raise_if_cancelled()
            if kind == "item":
                yield value
            elif kind == "error":
                raise value
            elif kind == "end":
                return
    finally:
        left.set()


def request_cancel(turn_id: str, owner: Optional[str], *,
                   reason: str = "stopped by the user") -> str:
    """Cancel a running turn. Returns 'cancelled', 'not_found' or 'not_yours'.

    A turn someone else started reads as not found to anyone but its owner would leak that it
    exists; 'not_yours' is returned so the route can answer with the same 404 either way while
    the log still says which it was.
    """
    with _LOCK:
        handle = _TURNS.get(str(turn_id or ""))
    if handle is None:
        return "not_found"
    if handle.owner is not None and handle.owner != owner:
        return "not_yours"
    handle.reason = reason
    handle.event.set()
    with _CHANGED:
        _CHANGED.notify_all()
    return "cancelled"


def running() -> int:
    with _LOCK:
        return len(_TURNS)


def places() -> Dict[str, int]:
    """How many turns work, and how many wait: what a restart would cut. Nobody waits for a tool
    that a stopped turn left running."""
    with _LOCK:
        return {name: sum(h.place == name for h in _TURNS.values()) for name in ("working", "waiting")}


__all__ = ["TooManyTurns", "TurnCancelled", "TurnHandle", "begin", "bound", "cancel_requested",
           "current", "end", "gone_on", "in_own_place", "in_place", "leave_behind", "places", "raise_if_cancelled",
           "request_cancel", "running", "until_stopped", "wait_for_place"]
