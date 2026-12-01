"""How long a tool call may take, and whether a failed one is tried again (architecture stage 141;
plugin-system-plan.md, mount point 3).

Before this, nothing on the path every tool call takes (``executor_factory.run_tool_with_memo``)
limited its time. Each tool carried its own: a code run 180 s, a satellite-embedding request
600 s, Overpass its own mirrors and attempts. A service that accepts a connection and never
answers held the turn for the whole of the tool's own limit.

**Declared, not decided here.** A tool's plugin declares ``ToolFlags(timeout_s=..., retries=...)``,
and an operator can set or override either per tool with ``AGENT_TOOL_TIMEOUTS`` and
``AGENT_TOOL_RETRIES`` (``name=value`` pairs, comma-separated). No built-in tool declares one: a
limit chosen without that tool's measured durations would cut off its legitimate long calls.

**A limit frees the turn.** The call runs in a helper thread. When it has not returned in time the
turn gets an error result naming the limit and goes on, and the server's request thread is the
turn's again. The helper thread cannot be stopped from Python and runs until the call returns;
its result is discarded. So that a service that has stopped answering cannot collect threads, a
tool with ``MAX_ABANDONED`` calls still running is refused at once, with the reason.

**A retry is for a call that raised,** and only for a tool that is ``idempotent``: a call with an
effect is never sent twice. A call that answered with an error answered, and is not retried; a
call that ran out of time is not retried either, since the first one may still be running.
"""
from __future__ import annotations

import contextvars
import logging
import os
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

TIMEOUTS_ENV = "AGENT_TOOL_TIMEOUTS"
RETRIES_ENV = "AGENT_TOOL_RETRIES"
MAX_RETRIES = 2
MAX_ABANDONED = 2

_LOCK = threading.Lock()
_ABANDONED: Dict[str, int] = {}


class ToolTimedOut(Exception):
    pass


def _pairs(env: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for part in (os.getenv(env) or "").split(","):
        name, sep, value = part.partition("=")
        if sep and name.strip() and value.strip():
            out[name.strip()] = value.strip()
    return out


def limits_for(name: str, flags: Any = None) -> Tuple[Optional[float], int, bool]:
    """``(timeout_s, retries, idempotent)`` for a tool: the operator's setting, else the
    deployment's profile (stage 153), else the plugin's declaration, else no limit and no retry."""
    timeout = getattr(flags, "timeout_s", None)
    retries = int(getattr(flags, "retries", 0) or 0)
    try:
        from agent_runtime import plugins

        configured = plugins.registry().profile.tool(name)
    except Exception:  # noqa: BLE001 - no registry, no profile; the rest still applies
        configured = {}
    if "timeout_s" in configured:
        timeout = float(configured["timeout_s"])
    if "retries" in configured:
        retries = int(configured["retries"])
    idempotent = bool(getattr(flags, "idempotent", True))
    try:
        if name in _pairs(TIMEOUTS_ENV):
            timeout = float(_pairs(TIMEOUTS_ENV)[name])
        if name in _pairs(RETRIES_ENV):
            retries = int(_pairs(RETRIES_ENV)[name])
    except ValueError:
        logger.warning("tool limits: a value for %s is not a number; using the declared one", name)
    timeout = timeout if timeout and timeout > 0 else None
    return timeout, max(0, min(retries, MAX_RETRIES)), idempotent


def abandoned(name: str) -> int:
    with _LOCK:
        return _ABANDONED.get(name, 0)


def _within(name: str, run: Callable[[], Any], timeout: float) -> Any:
    """``run()`` in a helper thread with this context; its result, or ``ToolTimedOut``."""
    box: Dict[str, Any] = {}
    done = threading.Event()
    ctx = contextvars.copy_context()

    def target() -> None:
        try:
            box["result"] = ctx.run(run)
        except BaseException as exc:  # noqa: BLE001 - handed back to the caller's thread
            box["error"] = exc
        finally:
            done.set()
            with _LOCK:
                if box.get("abandoned"):
                    _ABANDONED[name] = max(0, _ABANDONED.get(name, 0) - 1)

    thread = threading.Thread(target=target, name=f"tool-{name}", daemon=True)
    thread.start()
    if not done.wait(timeout):
        with _LOCK:
            # Checked under the lock the thread takes on its way out, so a call that finishes
            # at this instant is not counted as abandoned.
            if not done.is_set():
                box["abandoned"] = True
                _ABANDONED[name] = _ABANDONED.get(name, 0) + 1
                raise ToolTimedOut(name)
    if "error" in box:
        raise box["error"]
    return box["result"]


def timed_out_text(name: str, timeout: float) -> str:
    return (f"Error: {name} did not answer within {timeout:g} s, so this turn went on without it. "
            "The service behind it may be slow or not answering; the call may still be running, "
            "and its result will not be used. Try another way to get what it was for, or tell the "
            "user that it is not answering.")


def busy_text(name: str, timeout: float, count: int) -> str:
    return (f"Error: {name} was not called: {count} earlier call(s) to it did not answer within "
            f"{timeout:g} s and are still running, so the service behind it is very likely not "
            "answering. Do not call it again in this turn; use another way, or tell the user.")


def run_limited(name: str, run: Callable[[], Any], flags: Any = None,
                on_error: Optional[Callable[[str], Any]] = None) -> Any:
    """``run()`` under the tool's declared limits. With none it is ``run()`` exactly. A time-out or
    a refusal comes back as ``on_error(text)`` (a ToolMessage, from the caller), never raised."""
    timeout, retries, idempotent = limits_for(name, flags)
    if timeout is None and not retries:
        return run()
    make = on_error or (lambda text: text)
    if timeout is not None and abandoned(name) >= MAX_ABANDONED:
        logger.warning("tool %s refused: %d earlier calls still running", name, abandoned(name))
        return make(busy_text(name, timeout, abandoned(name)))
    attempts = 1 + (retries if idempotent else 0)
    for attempt in range(1, attempts + 1):
        started = time.monotonic()
        try:
            return _within(name, run, timeout) if timeout is not None else run()
        except ToolTimedOut:
            logger.warning("tool %s: no answer within %.0f s; the turn goes on without it", name, timeout)
            return make(timed_out_text(name, timeout))
        except Exception as exc:  # noqa: BLE001
            if attempt >= attempts:
                raise
            from agent_runtime import turn_control

            turn_control.raise_if_cancelled()
            logger.warning("tool %s raised after %.1f s (%s); trying again (%d of %d)", name,
                           time.monotonic() - started, type(exc).__name__, attempt + 1, attempts)
            if timeout is not None:
                # The time already spent counts: a retry may not stretch the call past its limit.
                timeout = max(1.0, timeout - (time.monotonic() - started))
    raise AssertionError("unreachable")


__all__ = ["MAX_ABANDONED", "MAX_RETRIES", "RETRIES_ENV", "TIMEOUTS_ENV", "ToolTimedOut",
           "abandoned", "busy_text", "limits_for", "run_limited", "timed_out_text"]
