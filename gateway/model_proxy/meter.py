"""What a call cost, whom to charge, and whether the turn is still inside its deadline.

**Pricing** is the agent's own: ``model_pricing.call_cost`` in dollars, and
``lumen_coins.call_coins`` in coins for a Lumen call, which is never priced at an OpenAI dollar
rate for the same model id (``streaming_trace.UsageCallbackHandler`` applies the same rule to the
turn's report). A model with neither price costs nothing against the limit and is recorded as
unpriced, as today.

**The limit** is the existing daily credit limit (``usage_limit``): a call is refused before it
is sent once the user's day is spent, and charged with ``usage_limit.charge`` once its usage is
known. A call that starts under the limit and ends over it is charged in full, and the user's
next call is refused. That is one call of overshoot, where the per-turn record allowed a whole
turn.

**The deadline** is the proxy's own clock. A turn's deadline starts at the first call the proxy
sees for it, so the agent cannot extend it by reporting a later start. A call made after
``AGENT_TURN_DEADLINE_SECONDS`` (default 1800; 0 disables) is refused. A call already in flight at
the deadline finishes; the next one is refused. A call with no turn id (a one-off helper call
outside a turn) has no deadline.
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional

DEADLINE_ENV = "AGENT_TURN_DEADLINE_SECONDS"
DEFAULT_DEADLINE_S = 1800.0
# A turn's first-seen time is kept this long after its deadline, then forgotten.
_KEEP_S = 6 * 3600
_MAX_TURNS = 20000


def deadline_seconds() -> Optional[float]:
    raw = (os.getenv(DEADLINE_ENV) or "").strip()
    try:
        value = float(raw) if raw else DEFAULT_DEADLINE_S
    except ValueError:
        value = DEFAULT_DEADLINE_S
    return value if value > 0 else None


def _span(seconds: float) -> str:
    if seconds < 120:
        return f"{seconds:.0f} seconds"
    return f"{seconds / 60:.0f} minutes"


class TurnClock:
    """First-seen time per turn id, bounded."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen: Dict[str, float] = {}

    def started(self, turn: str, now: Optional[float] = None) -> float:
        now = time.monotonic() if now is None else now
        with self._lock:
            first = self._seen.get(turn)
            if first is None:
                if len(self._seen) >= _MAX_TURNS:
                    cutoff = now - _KEEP_S
                    for k in [k for k, v in self._seen.items() if v < cutoff] or \
                            list(self._seen)[: _MAX_TURNS // 10]:
                        self._seen.pop(k, None)
                first = self._seen[turn] = now
            return first

    def past_deadline(self, turn: Optional[str], now: Optional[float] = None) -> Optional[str]:
        """The refusal sentence when ``turn`` is past its deadline, else None."""
        limit = deadline_seconds()
        if not turn or limit is None:
            return None
        now = time.monotonic() if now is None else now
        elapsed = now - self.started(turn, now)
        if elapsed <= limit:
            return None
        return (f"This turn has run for {_span(elapsed)}, past its limit of {_span(limit)}, so no "
                "further model calls are made for it. Ask again to continue from here.")


@dataclass
class Usage:
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    present: bool = False
    extra: Dict[str, Any] = field(default_factory=dict)


def _int(v: Any) -> int:
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


def usage_from(obj: Any) -> Optional[Usage]:
    """The ``usage`` of an OpenAI-shaped response or stream chunk, or None if it carries none."""
    if not isinstance(obj, Mapping):
        return None
    u = obj.get("usage")
    if not isinstance(u, Mapping):
        return None
    details_in = u.get("prompt_tokens_details") or {}
    details_out = u.get("completion_tokens_details") or {}
    return Usage(input_tokens=_int(u.get("prompt_tokens")),
                 cached_input_tokens=_int(details_in.get("cached_tokens")
                                          if isinstance(details_in, Mapping) else 0),
                 output_tokens=_int(u.get("completion_tokens")),
                 reasoning_tokens=_int(details_out.get("reasoning_tokens")
                                       if isinstance(details_out, Mapping) else 0),
                 present=True)


def price(provider: str, model: str, usage: Optional[Usage]) -> Dict[str, Optional[float]]:
    """``{"cost_usd", "cost_coins"}`` for one call; a currency it is not priced in is None."""
    if usage is None or not usage.present:
        return {"cost_usd": None, "cost_coins": None}
    if provider == "lumen":
        from agent_runtime import lumen_coins

        try:
            coins = lumen_coins.call_coins(model, usage.input_tokens, usage.output_tokens)
        except Exception:  # noqa: BLE001 - an unpriced call is recorded as unpriced
            coins = None
        return {"cost_usd": None, "cost_coins": coins}
    from agent_runtime.model_pricing import call_cost

    return {"cost_usd": call_cost(model, usage.input_tokens, usage.output_tokens,
                                  usage.cached_input_tokens),
            "cost_coins": None}


def over_limit(owner: Optional[str]) -> Optional[Dict[str, Any]]:
    """``usage_limit.refusal`` for this user, or None (also None for an anonymous call)."""
    if not owner:
        return None
    from agent_runtime import usage_limit

    try:
        return usage_limit.refusal(owner)
    except Exception:  # noqa: BLE001 - a broken ledger must not lock everyone out (as api/server)
        return None


def charge(owner: Optional[str], cost: Mapping[str, Optional[float]]) -> Optional[Dict[str, Any]]:
    if not owner or (not cost.get("cost_usd") and not cost.get("cost_coins")):
        return None
    from agent_runtime import usage_limit

    return usage_limit.charge(owner, coins=cost.get("cost_coins"), usd=cost.get("cost_usd"))
