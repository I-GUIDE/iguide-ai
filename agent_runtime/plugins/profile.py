"""A deployment's profile: which plugins it runs, and their config, in one file (architecture stage
153; plugin-system-plan.md, step 6, "Profiles: a deployment is a named list of plugins").

Before this a deployment's plugin set was what ``AGENT_PLUGINS_DISABLED`` left out of everything,
and a tool's limits were ``AGENT_TOOL_TIMEOUTS`` pairs (stage 141): two environment variables
whose values said nothing about which deployment they described or why.

``AGENT_PROFILE`` names a JSON file: a path, or a name under ``deploy/profiles/`` (``prototype``
reads ``deploy/profiles/prototype.json``)::

    {
      "name": "prototype",
      "about": "the team's prototype server",
      "extends": "base",
      "plugins": {"disabled": ["subagents"]},
      "tools": {"embed_zones": {"timeout_s": 900}},
      "admin": {"scope": "plugin"}
    }

- ``plugins`` has ``enabled`` (the complete list) or ``disabled`` (left out of everything), not
  both. An id that names no plugin stops the boot (``PluginRegistry`` raises), as it always did.
- ``tools`` sets ``timeout_s`` and ``retries`` per tool, over what the tool's plugin declares;
  ``AGENT_TOOL_TIMEOUTS`` and ``AGENT_TOOL_RETRIES`` still win over the profile.
- ``admin`` sets what a change made in admin mode may touch at most (``scope``, stage 355): ``plugin``
  is one plugin package and its tests; ``core``, the default, is all that the gate can grade.
- ``extends`` names a profile this one builds on. Config merges key by key: a mapping merges into
  the base's, anything else replaces it. For the plugins, the nearest ``enabled`` list is the
  complete list, and every ``disabled`` from there up the stack is left out of it. A cycle, a missing file, invalid JSON or an unknown key
  stops the boot: a profile that is misread must not run as a different deployment.
- ``AGENT_PLUGINS_DISABLED`` still applies on top of the profile, so an operator can leave one more
  plugin out for a while without editing the file.

The profile is read once, when the registry is built, which is at boot. There is no reload: a
recreate already cuts off live turns.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from agent_runtime.plugins.manifest import PluginError

ENV = "AGENT_PROFILE"
ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / "deploy" / "profiles"

_KEYS = {"name", "about", "extends", "plugins", "tools", "admin"}
_PLUGIN_KEYS = {"enabled", "disabled"}
_TOOL_KEYS = {"timeout_s", "retries"}
#: What an admin's change may touch at most, the narrower first (stage 355).
ADMIN_SCOPES = ("plugin", "core")


@dataclass(frozen=True)
class Profile:
    name: str
    about: str = ""
    #: The files read, the named one first and the base it extends last.
    paths: Tuple[str, ...] = ()
    enabled: Optional[Tuple[str, ...]] = None
    disabled: Tuple[str, ...] = ()
    tools: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    admin_scope: str = ADMIN_SCOPES[-1]

    def tool(self, name: str) -> Mapping[str, Any]:
        return self.tools.get(name) or {}


#: The profile of a deployment that names none: every plugin, nothing configured.
NONE = Profile(name="")


def _path(ref: str, relative_to: Optional[Path] = None) -> Path:
    ref = str(ref).strip()
    if not ref:
        raise PluginError("a profile reference is empty")
    if "/" not in ref and not ref.endswith(".json"):
        return DIRECTORY / f"{ref}.json"
    path = Path(ref)
    if not path.is_absolute():
        path = (relative_to.parent if relative_to else ROOT) / path
    return path


def _read(path: Path) -> Dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise PluginError(f"profile {path}: no such file") from None
    except ValueError as exc:
        raise PluginError(f"profile {path}: not valid JSON ({exc})") from None
    if not isinstance(raw, dict):
        raise PluginError(f"profile {path}: must be a JSON object")
    unknown = sorted(set(raw) - _KEYS)
    if unknown:
        raise PluginError(f"profile {path}: unknown key(s) {', '.join(unknown)}; "
                          f"a profile has {', '.join(sorted(_KEYS))}")
    plugins = raw.get("plugins", {})
    if not isinstance(plugins, dict) or set(plugins) - _PLUGIN_KEYS:
        raise PluginError(f"profile {path}: plugins takes enabled or disabled, a list of ids")
    if "enabled" in plugins and "disabled" in plugins:
        raise PluginError(f"profile {path}: plugins has enabled and disabled; give one")
    for key in _PLUGIN_KEYS & set(plugins):
        ids = plugins[key]
        if not isinstance(ids, list) or not all(isinstance(i, str) and i for i in ids):
            raise PluginError(f"profile {path}: plugins.{key} must be a list of plugin ids")
    tools = raw.get("tools", {})
    if not isinstance(tools, dict):
        raise PluginError(f"profile {path}: tools must map tool names to their settings")
    for name, settings in tools.items():
        if not isinstance(settings, dict) or set(settings) - _TOOL_KEYS:
            raise PluginError(f"profile {path}: tools.{name} takes {', '.join(sorted(_TOOL_KEYS))}")
        for key, value in settings.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise PluginError(f"profile {path}: tools.{name}.{key} must be a number, 0 or more")
    admin = raw.get("admin", {})
    if not isinstance(admin, dict) or set(admin) - {"scope"} or admin.get("scope", "core") not in ADMIN_SCOPES:
        raise PluginError(f"profile {path}: admin takes scope, {' or '.join(ADMIN_SCOPES)}")
    return raw


def _merge(base: Dict[str, Any], over: Mapping[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for key, value in over.items():
        if isinstance(value, Mapping) and isinstance(out.get(key), Mapping):
            out[key] = _merge(dict(out[key]), value)
        else:
            out[key] = value
    return out


def load(ref: str) -> Profile:
    """The profile ``ref`` names, with the profiles it extends merged under it."""
    chain: List[Tuple[Path, Dict[str, Any]]] = []
    path: Optional[Path] = _path(ref)
    seen: List[Path] = []
    while path is not None:
        resolved = path.resolve()
        if resolved in seen:
            raise PluginError("profile extends itself: " + " -> ".join(str(p) for p in [*seen, resolved]))
        seen.append(resolved)
        raw = _read(path)
        chain.append((path, raw))
        parent = raw.get("extends")
        path = _path(parent, relative_to=path) if parent else None
    merged: Dict[str, Any] = {}
    enabled: Optional[List[str]] = None
    disabled: List[str] = []
    for _, raw in reversed(chain):          # the base first, the named profile last
        plugins = raw.get("plugins") or {}
        # A profile's `enabled` is a new complete list, and drops what its bases left out;
        # every `disabled` after it in the stack is applied on top.
        if "enabled" in plugins:
            enabled, disabled = list(plugins["enabled"]), []
        disabled += [i for i in plugins.get("disabled", []) if i not in disabled]
        merged = _merge(merged, {k: v for k, v in raw.items() if k not in ("extends", "plugins")})
    return Profile(
        name=str(merged.get("name") or Path(chain[0][0]).stem),
        about=str(merged.get("about") or ""),
        paths=tuple(str(p) for p, _ in chain),
        enabled=tuple(enabled) if enabled is not None else None,
        disabled=tuple(disabled),
        tools={k: dict(v) for k, v in (merged.get("tools") or {}).items()},
        admin_scope=(merged.get("admin") or {}).get("scope") or ADMIN_SCOPES[-1],
    )


def current() -> Profile:
    """The deployment's profile: the file ``AGENT_PROFILE`` names, or none."""
    ref = (os.getenv(ENV) or "").strip()
    return load(ref) if ref else NONE


__all__ = ["ADMIN_SCOPES", "DIRECTORY", "ENV", "NONE", "Profile", "current", "load"]
