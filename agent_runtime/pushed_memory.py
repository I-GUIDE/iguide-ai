"""A conversation's history pushed into a turn by the gateway, and the turn's record taken out
(gateway G3b).

Without the gateway the agent reads and writes the conversation store itself:
``stream_agent_chat_events`` loads the history with ``get_or_create_memory`` and saves the turn with
``save_turn_trace`` and ``update_memory``. With the gateway answering storage, the gateway loads the
history and sends it with the turn. The agent's internal route (``api/internal_routes.py``) puts it
here for the length of the stream. The service then reads the history from here instead of the
store, and leaves the turn's record here instead of writing it. The internal route appends the record
to the stream as its last event, and the gateway writes it.

Unset (every request that did not come through the gateway's internal route), nothing changes: the
service reads and writes the store exactly as before.

The record holds exactly the arguments the service would have passed to the two writes, so the
gateway's write is the agent's write made in another process.

A rewind (an edited earlier message, stage 183) is decided here and stored there: ``rewindTo`` says
the gateway will cut its store to that many turns, the agent cuts its own stores and this copy, and
the internal route tells the gateway at once (stage 340).
"""
from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class PushedTurn:
    """``memory_id``: the conversation the gateway loaded (``memoryId or threadId``, or the one it
    created for a turn that named neither). ``history``: its ``chat_history``. ``load_error``: set
    when the gateway could not load it, so the agent warns and falls back exactly as it does when
    its own load fails. The two writes are filled in by the service."""
    memory_id: Optional[str]
    history: List[Dict[str, Any]] = field(default_factory=list)
    load_error: Optional[str] = None
    # The conversation id whose ownership the gateway asserted for this turn (G3d). The agent's
    # own assertion of exactly this id is then not repeated: `memory_module.assert_owner`.
    checked: Optional[str] = None
    trace: Optional[Dict[str, Any]] = None
    memory: Optional[Dict[str, Any]] = None
    # The turns the gateway will keep if the agent rewinds (stage 340), and whether it has.
    rewind_to: Optional[int] = None
    rewound: bool = False

    def rewind(self) -> int:
        """Keep the history's first ``rewind_to`` turns. Returns how many went."""
        dropped = len(self.history[self.rewind_to:])
        self.history = self.history[:self.rewind_to]
        self.rewound = True
        return dropped

    def record(self) -> Optional[Dict[str, Any]]:
        """What the gateway writes, or None when the turn wrote nothing."""
        if self.trace is None and self.memory is None:
            return None
        return {"memory_id": self.memory_id, "trace": self.trace, "memory": self.memory}


_PUSHED: ContextVar[Optional[PushedTurn]] = ContextVar("gateway_pushed_turn", default=None)


def current() -> Optional[PushedTurn]:
    return _PUSHED.get()


def push(turn: PushedTurn) -> Token:
    return _PUSHED.set(turn)


def reset(token: Token) -> None:
    _PUSHED.reset(token)


def from_envelope(value: Any) -> Optional[PushedTurn]:
    """The envelope's ``gatewayMemory`` as a ``PushedTurn``, or None when absent. A malformed value
    raises: it can only be a gateway bug, and reading it as "no history" would answer the turn
    with the conversation silently forgotten."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("gatewayMemory must be an object")
    history = value.get("history") or []
    if not isinstance(history, list):
        raise ValueError("gatewayMemory.history must be a list")
    memory_id = value.get("memoryId")
    error = value.get("loadError")
    checked = value.get("checked")
    return PushedTurn(memory_id=str(memory_id) if memory_id else None,
                      history=[h for h in history if isinstance(h, dict)],
                      load_error=str(error) if error else None,
                      checked=str(checked) if checked else None,
                      rewind_to=value.get("rewindTo"))


def owner_checked(memory_id: Any) -> bool:
    """Whether the gateway asserted this conversation's ownership for the turn now running."""
    turn = _PUSHED.get()
    return bool(turn is not None and turn.checked and str(memory_id) == turn.checked)


__all__ = ["PushedTurn", "current", "push", "reset", "from_envelope", "owner_checked"]
