"""Users' hooks, run in the sandbox (plugin-system-plan.md, "Four ways a plugin can take part in
the loop", route 2; architecture stage 123).

A sandboxed plugin (stage 121) may declare hooks beside, or instead of, its tool:

- ``before_tool`` for the tools it names: it gets ``{"name", "args"}`` and answers allow, ask or
  deny, with a reason. An ask goes through the host's approval (stage 108), as a rule's does.
- ``answer_check``: it gets ``{"answer", "task", "tool_calls"}`` and returns an observation the
  loop hands back for one retry, or nothing.

**They run where the plugin's tool runs:** the code sandbox, with no network, no secrets, no other
user's data, and here not even the conversation's files: only the payload the host hands over.
Only the hooks of plugins the turn's own signed-in user installed run, so a hook changes nothing
for anyone else.

**A guard fails closed.** A ``before_tool`` hook that times out, crashes, prints nothing or answers
something other than allow, ask or deny denies the call, and the reason says which guard and why,
so the model and the user can see it was the guard and not the tool. An answer check fails open: a
broken check raises no observation.

**Each guarded call costs a sandbox run,** so a guard names the tools it guards (no wildcard), a
turn asks a guard once per distinct call, and ``AGENT_USER_HOOK_TIMEOUT`` (seconds, default 30)
bounds each run.
"""
from __future__ import annotations

import json
import logging
import os
import weakref
from typing import Any, Dict, List, Mapping, Optional, Tuple

logger = logging.getLogger(__name__)

TIMEOUT_ENV = "AGENT_USER_HOOK_TIMEOUT"
DEFAULT_TIMEOUT = 30
MAX_PAYLOAD_CHARS = 20000
MAX_OBSERVATION_CHARS = 1500
VERDICTS = ("allow", "ask", "deny")


def timeout() -> int:
    try:
        return max(5, min(int(os.getenv(TIMEOUT_ENV) or DEFAULT_TIMEOUT), 300))
    except ValueError:
        return DEFAULT_TIMEOUT


def _clip(value: Any) -> Any:
    """A payload no larger than the sandbox needs: values past the limit become a marked string."""
    text = json.dumps(value, default=str)
    if len(text) <= MAX_PAYLOAD_CHARS:
        return json.loads(text)
    return text[:MAX_PAYLOAD_CHARS] + "…(cut)"


# Per turn: the guards read once, and each distinct call's answer. Keyed by the turn's event log
# (turn_log.active()), since every call gets a fresh TurnContext; gone with the log.
_PER_TURN: "weakref.WeakKeyDictionary[Any, Dict[str, Any]]" = weakref.WeakKeyDictionary()


def _turn_cache() -> Optional[Dict[str, Any]]:
    from agent_runtime import turn_log

    log = turn_log.active()
    if log is None:
        return None
    try:
        return _PER_TURN.setdefault(log, {})
    except TypeError:  # not weak-referenceable: no cache, every call asks
        return None


def _installed(ctx: Any) -> List[Tuple[Dict[str, Any], Dict[str, bytes]]]:
    """The caller's installed plugins that declare hooks, read once per turn."""
    cache = _turn_cache()
    if cache is not None and "installed" in cache:
        return cache["installed"]
    from agent_runtime import identity, user_skills

    try:
        user = identity.personal_user()
        found = [(r, f) for r, f in user_skills.installed_plugins(user) if r.get("hooks")] if user else []
    except Exception:  # noqa: BLE001 - the store unreadable is "no hooks", logged
        logger.warning("users' hooks: the store could not be read", exc_info=True)
        found = []
    if cache is not None:
        cache["installed"] = found
    return found


def _label(record: Mapping[str, Any]) -> str:
    return f"{record.get('author') or 'user'}/{record.get('name') or 'plugin'}"


def _code_exec_on(ctx: Any) -> bool:
    from agent_runtime.code_execution import is_code_exec_enabled

    value = getattr(ctx, "code_exec", None)
    return bool(value) if value is not None else is_code_exec_enabled()


def guards_for(tool_name: str, ctx: Any) -> List[Tuple[Dict[str, Any], Dict[str, bytes]]]:
    return [(r, f) for r, f in _installed(ctx)
            if tool_name in ((r.get("hooks") or {}).get("before_tool") or {}).get("tools", [])]


def before_tool(call: Mapping[str, Any], ctx: Any) -> Optional[Tuple[str, str, str]]:
    """The most restrictive answer of the caller's guards for this call, as
    ``(verdict, reason, guard)``, or None when no guard names the tool."""
    name = str(call.get("name") or "")
    guards = guards_for(name, ctx)
    if not guards:
        return None
    from agent_runtime import sandboxed_plugins

    cache = _turn_cache()
    memo: Dict[str, Tuple[str, str, str]] = cache.setdefault("answers", {}) if cache is not None else {}
    payload = {"name": name, "args": _clip(call.get("args") or {})}
    rank = {v: i for i, v in enumerate(VERDICTS)}
    worst: Optional[Tuple[str, str, str]] = None
    for record, files in guards:
        label = _label(record)
        key = json.dumps([record.get("id"), record.get("version"), payload], sort_keys=True, default=str)
        if key in memo:
            answer = memo[key]
        elif not _code_exec_on(ctx):
            answer = ("deny", f"your guard {label} runs in the code sandbox, which is off for this "
                      f"turn, so {name} was not run", label)
        else:
            ok, value, error = sandboxed_plugins.run_hook(record, files, "before_tool", payload,
                                                          timeout=timeout())
            if not ok:
                logger.warning("guard %s on %s failed: %s", label, name, error[:300])
                answer = ("deny", f"your guard {label} did not answer ({error.strip()[:300]}), so "
                          f"{name} was not run; a guard that fails denies", label)
            else:
                verdict = str((value or {}).get("decision") or "allow").lower()
                reason = str((value or {}).get("reason") or "")[:500]
                if verdict not in VERDICTS:
                    answer = ("deny", f"your guard {label} answered {verdict!r}, not allow, ask or "
                              f"deny, so {name} was not run", label)
                else:
                    answer = (verdict, f"{label}: {reason}" if reason else f"{label} answered {verdict}",
                              label)
            memo[key] = answer
        logger.info("guard %s on %s: %s", label, name, answer[0])
        if worst is None or rank[answer[0]] > rank[worst[0]]:
            worst = answer
        if worst[0] == "deny":
            break
    return worst


def answer_check(turn: Mapping[str, Any], ctx: Any) -> Optional[str]:
    """The first observation one of the caller's answer checks raises, or None."""
    checks = [(r, f) for r, f in _installed(ctx) if (r.get("hooks") or {}).get("answer_check")]
    if not checks or not _code_exec_on(ctx):
        return None
    from agent_runtime import sandboxed_plugins

    payload = {"answer": str(turn.get("answer") or "")[:MAX_PAYLOAD_CHARS],
               "task": str(turn.get("task") or "")[:4000],
               "tool_calls": _clip([{"name": c.get("name"), "args": c.get("args")}
                                    for c in (turn.get("tool_calls") or []) if isinstance(c, Mapping)])}
    for record, files in checks:
        ok, value, error = sandboxed_plugins.run_hook(record, files, "answer_check", payload,
                                                      timeout=timeout())
        if not ok:
            logger.warning("answer check %s failed (no observation): %s", _label(record), error[:300])
            continue
        if value:
            return f"[your check {_label(record)}] " + str(value)[:MAX_OBSERVATION_CHARS]
    return None


__all__ = ["DEFAULT_TIMEOUT", "TIMEOUT_ENV", "answer_check", "before_tool", "guards_for", "timeout"]
