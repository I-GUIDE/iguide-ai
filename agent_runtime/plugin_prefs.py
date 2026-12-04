"""Which built-in tools a user has switched off for their own turns (architecture stage 125).

A built-in plugin is on or off for the whole deployment (``AGENT_PLUGINS_DISABLED``, the feature
flags). This is the per-user layer under that: a signed-in user may switch off a built-in plugin
that binds tools, and from their next turn its tools are not bound, so the model never sees them.
Before this, the only way was a rule that refused the tool, which still offered it to the model and
cost a step each time it was called.

**It only removes tools.** Guards and checks (``before_tool``, ``turn_end_check``) are not
switchable: they are the deployment's policy, and a user's own rules or hooks are managed where they
are kept. A user cannot switch ON what the deployment left off; the deployment always wins.

Plugins a user already controls elsewhere are not listed: ``user_plugins`` (their own tools, each
installed or uninstalled) and ``create_mode`` (the composer's toggle).

**Installs (stage 182).** A built-in whose manifest says ``offer="install"`` (an admin-made plugin)
is the other way round: off until the user installs it from the Tools tab's Market, and off again
when they uninstall it. It is not switchable, since uninstalling is its off switch. The same file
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

#: Switched per item or per turn elsewhere, so not offered here.
NOT_SWITCHABLE = frozenset({"user_plugins", "create_mode"})


class PrefsError(ValueError):
    pass


def switchable() -> List[str]:
    """Ids of the loaded plugins a user may switch off: those that bind tools."""
    from agent_runtime import plugins

    return [p.id for p in plugins.registry().plugins()
            if p.tools is not None and p.id not in NOT_SWITCHABLE and p.offer != "install"]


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
    off = sorted(switched_off_for_turn())
    if not off:
        return ""
    from agent_runtime import plugins

    reg = plugins.registry()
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

__all__ = ["NOT_SWITCHABLE", "PrefsError", "as_all_installed", "disabled", "installable", "installed", "market_note", "not_installed_for_turn",
           "off_for_turn", "save", "note_for_turn", "set_installed", "set_on", "switched_off_for_turn", "switchable"]
