"""Which built-in tools a user has switched off for their own turns (architecture stage 125).

A built-in plugin is on or off for the whole deployment (``AGENT_PLUGINS_DISABLED``, the feature
flags). This is the per-user layer under that: a signed-in user may switch off a built-in plugin
that binds tools, and from their next turn its tools are not bound, so the model never sees them.
Before this, the only way was a rule that refused the tool, which still offered it to the model and
cost a step each time it was called.

**What only changes the user's own turns is theirs to switch (stage 185).** That is every plugin
that binds tools (create mode included: switched off, its composer button goes too), and every
plugin whose only hooks shape the turn for the model: a prompt section, step context, a restriction
of the tool list, a note on a result, an answer to a failed model request. Guards and checks
(``before_tool``, ``turn_end_check``) and the map's delivery (``after_tool``) are the deployment's
policy and stay on: ``always_on()`` lists them with the reason, so the Tools tab can say why. A
switchable plugin that also guards (``compute_env``) keeps its guard when switched off. A user's own
rules or hooks are managed where they are kept. A user cannot switch ON what the deployment left
off; the deployment always wins.

``user_plugins`` is not one switch: it binds the user's own tools, and each of those is switched on
its own (``user_skills.set_on``).

Until stage 185 only tool-binding plugins could be switched, create mode was left to its toggle,
and a Market built-in could only be uninstalled. The same page then had three kinds of control for
one question, "is this part of my turns", and helpers with no tools had none.

**Installs (stage 182).** A built-in whose manifest says ``offer="install"`` (an admin-made plugin)
is the other way round: off until the user installs it from the Tools tab's Market, and off again
when they uninstall it. Installed, it has the same on/off switch as any other (stage 185), so it can
be paused without losing the install. The same file
holds both lists. An installed plugin still binds only where its own gate is open, and the
deployment still wins: a plugin the deployment left out cannot be installed.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

#: Set while the shared tool list is built (``catalog.describe``): it describes the deployment,
#: so a Market built-in is drawn as if installed, and nobody's installs leak into it.
_ALL_INSTALLED: contextvars.ContextVar[bool] = contextvars.ContextVar("plugin_prefs_all_installed",
                                                                     default=False)


class as_all_installed:
    """``with as_all_installed():`` every Market built-in counts as installed (stage 182)."""

    def __enter__(self) -> "as_all_installed":
        self._token = _ALL_INSTALLED.set(True)
        return self

    def __exit__(self, *exc: Any) -> None:
        _ALL_INSTALLED.reset(self._token)

#: Switched per item elsewhere (each of the user's own tools), so not offered here.
NOT_SWITCHABLE = frozenset({"user_plugins"})

#: Hooks that only shape the turn the model sees. A plugin with any of these, or with tools, is
#: the user's to switch.
_AID_HOOKS = ("prompt_sections", "step_context", "restrict", "result_note", "on_request_error")

#: Hooks that are the deployment's policy, with what the Tools tab says about each.
_POLICY_HOOKS = (("before_tool", "guards tool calls"), ("turn_end_check", "checks the answer"),
                 ("after_tool", "delivers results"))


class PrefsError(ValueError):
    pass


def _is_switchable(plugin: Any) -> bool:
    if plugin.id in NOT_SWITCHABLE:
        return False
    return plugin.tools is not None or any(getattr(plugin, h, None) is not None for h in _AID_HOOKS)


def switchable() -> List[str]:
    """Ids of the loaded plugins a user may switch off: those that bind tools or only shape the
    turn (stage 185), Market built-ins included."""
    from agent_runtime import plugins

    return [p.id for p in plugins.registry().plugins() if _is_switchable(p)]


def always_on() -> Dict[str, str]:
    """``{id: reason}`` for the loaded plugins a user cannot switch: the deployment's guards,
    checks and delivery. The reason says which, in the words the Tools tab shows."""
    from agent_runtime import plugins

    out: Dict[str, str] = {}
    for p in plugins.registry().plugins():
        if _is_switchable(p) or p.id in NOT_SWITCHABLE:
            continue
        does = [words for hook, words in _POLICY_HOOKS if getattr(p, hook, None) is not None]
        if does:
            out[p.id] = "the deployment's: it " + " and ".join(does)
    return out


def installable() -> List[str]:
    """Ids of the loaded plugins offered through the Market (``offer="install"``)."""
    from agent_runtime import plugins

    return [p.id for p in plugins.registry().plugins() if p.offer == "install"]


def _path(user_id: str) -> Path:
    from agent_runtime.file_store import storage_root

    directory = storage_root() / "plugin_prefs"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{hashlib.sha256(user_id.encode('utf-8')).hexdigest()[:32]}.json"


def _uid(user: Any) -> Optional[str]:
    return getattr(user, "id", None) or (user if isinstance(user, str) else None)


def _read(uid: str) -> Dict[str, Any]:
    try:
        data = json.loads(_path(uid).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("plugin_prefs: unreadable, nothing switched off or installed: %s", exc)
        return {}
    return data if isinstance(data, dict) else {}


def _write(uid: str, data: Dict[str, Any]) -> None:
    path = _path(uid)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def disabled(user: Any) -> List[str]:
    """The plugin ids *user* switched off; none for nobody. An unreadable file is none, logged."""
    uid = _uid(user)
    if not uid:
        return []
    allowed = set(switchable())
    return [i for i in _read(uid).get("disabled") or [] if isinstance(i, str) and i in allowed]


def installed(user: Any) -> List[str]:
    """The Market built-ins *user* installed; none for nobody. Ids no longer offered are dropped."""
    uid = _uid(user)
    if not uid:
        return []
    allowed = set(installable())
    return [i for i in _read(uid).get("installed") or [] if isinstance(i, str) and i in allowed]


def set_installed(user: Any, plugin_id: str, on: bool) -> List[str]:
    """Install or uninstall one Market built-in for *user*; the ids now installed."""
    uid = _uid(user)
    if not uid:
        raise PrefsError("sign in to install tools for yourself")
    allowed = set(installable())
    if plugin_id not in allowed:
        raise PrefsError(f"not a built-in offered in the Market: {plugin_id}; these are: "
                         f"{', '.join(sorted(allowed)) or 'none'}")
    current = set(installed(user))
    (current.add if on else current.discard)(plugin_id)
    data = _read(uid)
    data["installed"] = sorted(current)
    _write(uid, data)
    return data["installed"]


def save(user: Any, ids: Any) -> List[str]:
    uid = _uid(user)
    if not uid:
        raise PrefsError("sign in to switch tools off for yourself")
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise PrefsError("send disabled as a list of plugin ids")
    allowed = set(switchable())
    unknown = [i for i in ids if i not in allowed]
    if unknown:
        raise PrefsError(f"not a built-in that can be switched off: {', '.join(unknown)}; "
                         f"these can: {', '.join(sorted(allowed))}")
    kept = sorted(set(ids))
    data = _read(uid)
    data["disabled"] = kept
    _write(uid, data)
    return kept


def set_on(user: Any, plugin_id: str, on: bool) -> List[str]:
    current = set(disabled(user))
    (current.discard if on else current.add)(plugin_id)
    return save(user, sorted(current))


def off_for_turn() -> frozenset:
    """What ``resolve_tools`` leaves out for the turn's caller: the built-ins they switched off,
    and the Market built-ins they have not installed (stage 182)."""
    return switched_off_for_turn() | not_installed_for_turn()


def switched_off_for_turn() -> frozenset:
    from agent_runtime import identity

    try:
        return frozenset(disabled(identity.personal_user()))
    except Exception:  # noqa: BLE001 - the switches unreadable: nothing is switched off, logged
        logger.warning("plugin_prefs: could not read the caller's switches", exc_info=True)
        return frozenset()


def not_installed_for_turn() -> frozenset:
    """The Market built-ins the turn's caller has not installed. All of them for nobody, and all of
    them when the installs cannot be read: an uninstalled plugin must not join a turn."""
    from agent_runtime import identity

    if _ALL_INSTALLED.get():
        return frozenset()
    try:
        offered = frozenset(installable())
    except Exception:  # noqa: BLE001
        logger.warning("plugin_prefs: could not list the Market built-ins", exc_info=True)
        return frozenset()
    if not offered:
        return frozenset()
    try:
        return offered - frozenset(installed(identity.personal_user()))
    except Exception:  # noqa: BLE001
        logger.warning("plugin_prefs: could not read the caller's installs", exc_info=True)
        return offered


def note_for_turn() -> str:
    """What the loop is told about the caller's switched-off built-ins, or "" for none.

    Measured live (stage 125): with terrain switched off and no word about it, "compute the slope
    map around Urbana" spent 105 s on workarounds (a geodata search, code that tried to fetch
    elevation) before giving up. Told, the model can say which tools are off and where to switch
    them back on."""
    from agent_runtime import plugins

    reg = plugins.registry()
    # Only tools the request could need: a helper switched off, or create mode (which needs the
    # user's own toggle anyway), is nothing the model should mention (stage 185).
    off = []
    for pid in sorted(switched_off_for_turn()):
        try:
            plugin = reg.get(pid)
        except Exception:  # noqa: BLE001
            continue
        if plugin.tools is not None and pid != "create_mode" and plugin.offer != "install":
            off.append(pid)
    if not off:
        return ""
    parts = []
    for pid in off:
        try:
            plugin = reg.get(pid)
            about = plugin.about or plugin.summary or ""
        except Exception:  # noqa: BLE001
            about = ""
        parts.append(f"{pid} ({about})" if about else pid)
    return ("\nThe user switched off these built-in tools for their own turns, so they are not "
            "available: " + "; ".join(parts) + ". If the request needs one, say so plainly and that "
            "they can switch it back on under Tools > Installed > Built-in tools, instead of "
            "working around it.\n")



def off_tools_for_turn() -> Dict[str, str]:
    """``{tool name: plugin id}`` for the tools the caller's switches leave out of their turns.

    For the capability answer (``capabilities.py``), which lists the deployment's tools from the
    factories and so knew nothing of a user's switches. On the prototype server (2026-12-04,
    stage 187.1), with terrain switched off, "Which of your tools are switched off right now?"
    was answered there, and it said there is no "off" list and named terrain as live. Each
    switched-off plugin's own factory names its tools, whatever its gate says this turn (the
    listing names the deployment's tools the same way). A plugin that cannot be built adds
    nothing; this never raises."""
    off = switched_off_for_turn()
    if not off:
        return {}
    out: Dict[str, str] = {}
    for pid in sorted(off):
        for name in _tool_names_of(pid):
            out[name] = pid
    return out


#: Seconds a plugin's tool names are kept. Building a factory is cheap for most plugins, but
#: ``mcp`` fetches its tools from remote servers (the prototype server's review, stage 187.1).
TOOL_NAMES_TTL_S = 600.0
_TOOL_NAMES: Dict[str, Any] = {}


def _tool_names_of(pid: str) -> List[str]:
    import time

    from agent_runtime import plugins

    hit = _TOOL_NAMES.get(pid)
    if hit is not None and time.monotonic() - hit[0] < TOOL_NAMES_TTL_S:
        return hit[1]
    names: List[str] = []
    try:
        plugin = plugins.registry().get(pid)
        if plugin.tools is not None:
            names = [str(t.name) for t in plugin.tools(plugins.TurnContext(peer="analyze", unified=True)) or []
                     if getattr(t, "name", None)]
    except Exception:  # noqa: BLE001 - a plugin that cannot be built names nothing, not cached
        logger.warning("plugin_prefs: could not list %s's tools", pid, exc_info=True)
        return []
    _TOOL_NAMES[pid] = (time.monotonic(), names)
    return names


def market_note(ctx: Any) -> str:
    """What the loop is told about Market built-ins the caller could install, or "" for none.

    Only those whose gate is open this turn, so the model never points at a tool that would not
    bind. The reason is stage 125's: told nothing, a model works around a missing tool instead of
    saying where it is."""
    try:
        missing = sorted(not_installed_for_turn())
    except Exception:  # noqa: BLE001
        return ""
    if not missing:
        return ""
    from agent_runtime import plugins

    reg = plugins.registry()
    parts = []
    for pid in missing:
        try:
            plugin = reg.get(pid)
            if not plugin.when(ctx):
                continue
        except Exception:  # noqa: BLE001 - a gate that raises reads as closed
            continue
        about = plugin.about or plugin.summary or ""
        parts.append(f"{pid} ({about})" if about else pid)
    if not parts:
        return ""
    return ("\nThese tools are available to install but this user has not installed them, so they "
            "are not in this turn: " + "; ".join(parts) + ". If the request needs one, say so and "
            "that they can install it under Tools > Market, instead of working around it.\n")

__all__ = ["NOT_SWITCHABLE", "always_on", "PrefsError", "as_all_installed", "disabled", "installable", "installed", "market_note", "not_installed_for_turn",
           "off_for_turn", "off_tools_for_turn", "save", "note_for_turn", "set_installed", "set_on", "switched_off_for_turn", "switchable"]
