"""How long a tool call may take, and whether a failed one is tried again (architecture stages 141
and 382; plugin-system-plan.md, mount point 3).

**Every call of a turn has a limit.** It is ``DEFAULT_S`` unless the tool's plugin declares another
(``ToolFlags(timeout_s=..., retries=...)``), the deployment's profile names one (``tools``), or the
operator does with ``AGENT_TOOL_TIMEOUTS`` and ``AGENT_TOOL_RETRIES`` (``name=value`` pairs,
comma-separated; 0 for no limit). The default is about ten times what the slowest analysis tool
took on 100,000 polygons. A tool that runs code, or asks a service that needs minutes, has a limit
of its own; it declares ``OWN_LIMIT``, so that the host steps in only where that one failed. Two
limits of nearly the same length would have to be changed together, and an operator can move the
tool's own one.

**A limit frees the turn.** The call runs in a helper thread. When it has not returned in time the
turn gets an error result naming the limit and goes on, and the server's request thread is the
turn's again. The helper thread cannot be stopped from Python and runs until the call returns; its
result is discarded, and so is what it would tell the page (``turn_control.gone_on``). So that a
service that has stopped answering cannot collect threads, a tool with ``MAX_ABANDONED`` calls given
up on in the last ``turn_control.LEFT_S`` and still running is refused at once, with the reason.

**Stop ends the wait for any tool.** What runs a user's code looks at Stop itself and kills the
code, which takes a moment: that is what ``GRACE_S`` is for. A tool that only waits for a service
cannot be ended, so the turn ends without it. Until the call returns it keeps a place of the
turn's user (``turn_control.leave_behind``), or asking and stopping again and again would start more
work than the server takes on.

**A retry is for a call that raised,** and only for a tool that is ``idempotent``: a call with an
effect is never sent twice. A call that answered with an error answered, and is not retried; a
call that ran out of time is not retried either, since the first one may still be running.

**The durations are in the log,** one line for each call. ``python -m agent_runtime.tool_limits``
reads such lines and says for each tool how long its calls took beside the limit it has::

    journalctl CONTAINER_NAME=agent-api --since "7 days ago" \\
      | docker compose exec -T agent-api python -m agent_runtime.tool_limits
"""
from __future__ import annotations

import contextvars
import logging
import os
import re
import sys
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from agent_runtime import scratch, turn_control
from agent_runtime.plugins.manifest import OWN_LIMIT

logger = logging.getLogger(__name__)

TIMEOUTS_ENV = "AGENT_TOOL_TIMEOUTS"
RETRIES_ENV = "AGENT_TOOL_RETRIES"
DEFAULT_S = 300.0
#: What a tool gets after Stop to end by itself. A code run was back within 0.3 s, measured.
GRACE_S = 3.0
MAX_RETRIES = 2
MAX_ABANDONED = 2

_LOCK = threading.Lock()
_ABANDONED: Dict[str, List[float]] = {}     # when each call that still runs was given up on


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
    deployment's profile (stage 153), else the plugin's declaration, else the default. *flags* is
    None for a tool that is no plugin's; it has only what an operator set for it."""
    timeout = getattr(flags, "timeout_s", None)
    if timeout is None and flags is not None:
        timeout = DEFAULT_S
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
        return sum(time.monotonic() - when < turn_control.LEFT_S for when in _ABANDONED.get(name, ()))


def _give_up(name: str) -> Callable[[], None]:
    """Count one more call of *name* that still runs. Returns what takes it off again once it
    ends. Both are called with the lock held."""
    when, running = time.monotonic(), _ABANDONED.setdefault(name, [])
    running.append(when)
    return lambda: running.remove(when)


def _keep_place() -> Callable[[], None]:
    """Keep a place for a call that a stopped turn leaves running, and return what gives it back."""
    place = turn_control.leave_behind()
    return lambda: turn_control.end(place)


def _within(name: str, run: Callable[[], Any], timeout: Optional[float]) -> Any:
    """``run()`` in a helper thread with this context; its result, or ``ToolTimedOut``, or
    ``TurnCancelled`` once the turn is stopped."""
    box: Dict[str, Any] = {}
    done, gone_on = threading.Event(), threading.Event()
    ctx = contextvars.copy_context()
    ctx.run(turn_control.GONE_ON.set, (*turn_control.GONE_ON.get(), gone_on))

    def target() -> None:
        try:
            box["result"] = ctx.run(run)
        except BaseException as exc:  # noqa: BLE001 - handed back to the caller's thread
            box["error"] = exc
        finally:
            done.set()
            with _LOCK:
                if "left" in box:
                    box["left"]()

    threading.Thread(target=target, name=f"tool-{name}", daemon=True).start()
    until = float("inf") if timeout is None else time.monotonic() + timeout
    stopped = False
    while not done.wait(min(turn_control.POLL_S, max(0.0, until - time.monotonic()))) \
            and time.monotonic() < until:
        if not stopped and turn_control.cancel_requested():
            stopped, until = True, min(until, time.monotonic() + GRACE_S)
    with _LOCK:
        # Under the lock the thread takes on its way out, so a call that finishes at this instant
        # is not counted as one that still runs.
        if not done.is_set():
            gone_on.set()
            box["left"] = _keep_place() if stopped else _give_up(name)
    if "left" in box:
        if stopped:
            logger.info("tool %s: still running after Stop; the turn ends without it", name)
            turn_control.raise_if_cancelled()
        raise ToolTimedOut(name)
    if "error" in box:
        raise box["error"]
    return box["result"]


def _clearing(run: Callable[[], Any]) -> Callable[[], Any]:
    """``run``, whose temporary folders go when it has really ended, also if the turn went on without it."""
    def cleared() -> Any:
        with scratch.cleared():
            return run()

    return cleared


def timed_out_text(name: str, timeout: float) -> str:
    return (f"Error: {name} did not finish within {timeout:g} s, so this turn goes on without it. "
            "The service behind it may not be answering, or this was too much work for one call; "
            "it may still be running, and its result will not be used. Ask it for less (a smaller "
            "area, fewer features), try another way, or tell the user what could not be done.")


def busy_text(name: str, timeout: float, count: int) -> str:
    return (f"Error: {name} was not called: {count} earlier call(s) to it did not finish within "
            f"{timeout:g} s and are still running. The service behind it may not be answering. Do "
            "not call it again in this turn; use another way, or tell the user.")


def run_limited(name: str, run: Callable[[], Any], flags: Any = None,
                on_error: Optional[Callable[[str], Any]] = None) -> Any:
    """``run()`` under the tool's limits, and ended by Stop. A time-out or a refusal comes back as
    ``on_error(text)`` (a ToolMessage, from the caller), never raised. A tool that is no plugin's
    (*flags* None) and has no limit of an operator's is ``run()`` exactly."""
    run = _clearing(run)
    timeout, retries, idempotent = limits_for(name, flags)
    if flags is None and timeout is None and not retries:
        return run()
    make = on_error or (lambda text: text)
    if timeout is not None and abandoned(name) >= MAX_ABANDONED:
        logger.warning("tool %s refused: %d earlier calls still running", name, abandoned(name))
        return make(busy_text(name, timeout, abandoned(name)))
    attempts = 1 + (retries if idempotent else 0)
    for attempt in range(1, attempts + 1):
        started, how = time.monotonic(), "answered"
        try:
            return _within(name, run, timeout)
        except ToolTimedOut:
            how = "given up"
            logger.warning("tool %s: no answer within %.0f s; the turn goes on without it", name, timeout)
            return make(timed_out_text(name, timeout))
        except Exception as exc:  # noqa: BLE001
            how = "raised"
            if attempt >= attempts:
                raise
            turn_control.raise_if_cancelled()
            logger.warning("tool %s raised after %.1f s (%s); trying again (%d of %d)", name,
                           time.monotonic() - started, type(exc).__name__, attempt + 1, attempts)
            if timeout is not None:
                # The time already spent counts: a retry may not stretch the call past its limit.
                timeout = max(1.0, timeout - (time.monotonic() - started))
        except BaseException:       # TurnCancelled
            how = "stopped"
            raise
        finally:
            logger.info(CALL_LINE, name, time.monotonic() - started, how)
    raise AssertionError("unreachable")


# --- what the calls took, from the log --------------------------------------------------------

CALL_LINE = "tool call: %s took %.2f s, %s"
_CALL_RE = re.compile(r"tool call: (\S+) took ([0-9.]+) s, (answered|raised|given up|stopped)")


def summary(lines: Iterable[str]) -> str:
    """A table of the calls that *lines* of the log record: one row for each tool, the slowest
    first. A call that was given up on or stopped says nothing about how long the tool takes, so it
    is only counted."""
    from agent_runtime import plugins

    seconds: Dict[str, List[float]] = {}
    ends: Dict[str, Dict[str, int]] = {}
    for line in lines:
        found = _CALL_RE.search(line)
        if found is None:
            continue
        name, took, how = found[1], float(found[2]), found[3]
        seconds.setdefault(name, [])
        ends.setdefault(name, {}).setdefault(how, 0)
        ends[name][how] += 1
        if how in ("answered", "raised"):
            seconds[name].append(took)
    if not seconds:
        return "No line of a tool call was read."
    rows = [("tool", "calls", "median", "95 %", "longest", "limit", "raised", "given up", "stopped")]
    for name in sorted(seconds, key=lambda n: -max(seconds[n], default=0.0)):
        took, limit = sorted(seconds[name]), limits_for(name, plugins.registry().flags(name))[0]
        at = [f"{took[min(len(took) - 1, int(share * len(took)))]:.1f}" if took else "" for share in (0.5, 0.95, 1)]
        rows.append((name, str(sum(ends[name].values())), *at,
                     "none" if limit is None else "its own" if limit == OWN_LIMIT else f"{limit:g}",
                     *(str(ends[name].get(how, "")) for how in ("raised", "given up", "stopped"))))
    wide = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(cell.ljust(w) if i == 0 else cell.rjust(w)
                               for i, (cell, w) in enumerate(zip(row, wide))) for row in rows)


__all__ = ["CALL_LINE", "DEFAULT_S", "GRACE_S", "MAX_ABANDONED", "MAX_RETRIES", "RETRIES_ENV",
           "TIMEOUTS_ENV", "ToolTimedOut", "abandoned", "busy_text", "limits_for", "run_limited",
           "summary", "timed_out_text"]


if __name__ == "__main__":
    print(summary(sys.stdin))
