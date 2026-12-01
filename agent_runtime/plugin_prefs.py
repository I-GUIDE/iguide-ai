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
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any, List, Optional

logger = logging.getLogger(__name__)

#: Switched per item or per turn elsewhere, so not offered here.
NOT_SWITCHABLE = frozenset({"user_plugins", "create_mode"})


class PrefsError(ValueError):
    pass


def switchable() -> List[str]:
    """Ids of the loaded plugins a user may switch off: those that bind tools."""
    from agent_runtime import plugins

    return [p.id for p in plugins.registry().plugins()
            if p.tools is not None and p.id not in NOT_SWITCHABLE]


def _path(user_id: str) -> Path:
    from agent_runtime.file_store import storage_root

    directory = storage_root() / "plugin_prefs"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{hashlib.sha256(user_id.encode('utf-8')).hexdigest()[:32]}.json"


def _uid(user: Any) -> Optional[str]:
    return getattr(user, "id", None) or (user if isinstance(user, str) else None)


def disabled(user: Any) -> List[str]:
    """The plugin ids *user* switched off; none for nobody. An unreadable file is none, logged."""
    uid = _uid(user)
    if not uid:
        return []
    try:
        data = json.loads(_path(uid).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        logger.warning("plugin_prefs: unreadable, nothing switched off: %s", exc)
        return []
    allowed = set(switchable())
    return [i for i in data.get("disabled") or [] if isinstance(i, str) and i in allowed]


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
    path = _path(uid)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"disabled": kept}, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return kept


def set_on(user: Any, plugin_id: str, on: bool) -> List[str]:
    current = set(disabled(user))
    (current.discard if on else current.add)(plugin_id)
    return save(user, sorted(current))


def off_for_turn() -> frozenset:
    """What ``resolve_tools`` leaves out for the turn's signed-in caller."""
    from agent_runtime import identity

    try:
        return frozenset(disabled(identity.personal_user()))
    except Exception:  # noqa: BLE001 - the switches unreadable: nothing is switched off, logged
        logger.warning("plugin_prefs: could not read the caller's switches", exc_info=True)
        return frozenset()


def note_for_turn() -> str:
    """What the loop is told about the caller's switched-off built-ins, or "" for none.

    Measured live (stage 125): with terrain switched off and no word about it, "compute the slope
    map around Urbana" spent 105 s on workarounds (a geodata search, code that tried to fetch
    elevation) before giving up. Told, the model can say which tools are off and where to switch
    them back on."""
    off = sorted(off_for_turn())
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


__all__ = ["NOT_SWITCHABLE", "PrefsError", "disabled", "off_for_turn", "save", "note_for_turn", "set_on", "switchable"]
