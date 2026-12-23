"""A deployment's profile: which plugins it runs, who may do what, and its limits, in one file
(architecture stages 153 and 365; plugin-system-plan.md, step 6, "Profiles: a deployment is a named
list of plugins").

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
      "admin": {"scope": "plugin"},
      "access": {"use": "contributor", "create": "admin", "share": "nobody"},
      "settings": {"AGENT_DAILY_CREDIT_LIMIT": 3, "AGENT_CODE_EXEC_EGRESS": "off"}
    }

- ``plugins`` has ``enabled`` (the complete list) or ``disabled`` (left out of everything), not
  both. An id that names no plugin stops the boot (``PluginRegistry`` raises), as it always did.
- ``tools`` sets ``timeout_s`` and ``retries`` per tool, over what the tool's plugin declares;
  ``AGENT_TOOL_TIMEOUTS`` and ``AGENT_TOOL_RETRIES`` still win over the profile.
- ``admin`` sets what a change made in admin mode may touch at most (``scope``, stage 355): ``plugin``
  is one plugin package and its tests; ``core``, the default, is all that the gate can grade.
- ``access`` says who may ``use`` the agent, ``create`` tools of their own, ``share`` them and
  ``moderate`` what others share (stage 365). Each takes a platform role by name, which means that
  role and those above it and the people that an admin has named (``agent_runtime/access.py``), or
  ``everyone``, or ``nobody``, which turns it off for all.
- ``settings`` sets what the code reads from the environment, for the settings in ``SETTINGS``: the
  limits, the network that code runs get, the switches of a feature. Secrets and addresses stay in
  the environment, and naming one here stops the boot. So does a setting that the environment sets
  to something else: which of the two was meant is not for the code to guess (``apply``).
- ``extends`` names a profile this one builds on. Config merges key by key: a mapping merges into
  the base's, anything else replaces it. For the plugins, the nearest ``enabled`` list is the
  complete list, and every ``disabled`` from there up the stack is left out of it. A cycle, a missing file, invalid JSON or an unknown key
  stops the boot: a profile that is misread must not run as a different deployment.
- ``AGENT_PLUGINS_DISABLED`` still applies on top of the profile, so an operator can leave one more
  plugin out for a while without editing the file.

``AGENT_PROFILE`` can also hold the JSON itself, so an operator can change one line of a shipped
profile without a new image: ``AGENT_PROFILE={"extends": "production", "settings": {...}}``.

The profile is read once, when the registry is built, which is at boot. There is no reload: a
recreate already cuts off live turns.

Standard library only: the gateway's services read their limits here too, and the egress proxy's
image carries this file by itself (``gateway/own_secrets.py``).
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, MutableMapping, Optional, Tuple

ENV = "AGENT_PROFILE"
ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / "deploy" / "profiles"

_KEYS = {"name", "about", "extends", "plugins", "tools", "admin", "access", "settings"}
_PLUGIN_KEYS = {"enabled", "disabled"}
_TOOL_KEYS = {"timeout_s", "retries"}
#: What an admin's change may touch at most, the narrower first (stage 355).
ADMIN_SCOPES = ("plugin", "core")


class PluginError(Exception):
    """A plugin that cannot be loaded, a tool list that cannot be resolved, or a profile that cannot be
    read."""


#: What ``access`` decides, and the setting that carries each: the role that has the right without being
#: named, on the platform's scale, which runs backwards (``agent_runtime/access.py`` reads them).
RIGHTS = {"use": "AGENT_MIN_ROLE", "create": "AGENT_CREATE_ROLE", "share": "AGENT_SHARE_ROLE",
          "moderate": "AGENT_SKILLS_MODERATOR_ROLE"}
NOBODY, EVERYONE = 0, 1000
#: The words ``access`` takes: the platform's roles (``identity.ROLE_NAMES``; a test holds them equal).
WHO = {"nobody": NOBODY, "super admin": 1, "admin": 2, "content moderator": 3, "contributor": 4,
       "trusted user plus": 5, "trusted user": 8, "untrusted user": 10, "everyone": EVERYONE}


def _flag(value: Any) -> str:
    if not isinstance(value, bool):
        raise ValueError("true or false")
    return "1" if value else "0"


def _number(least: float, whole: bool = True) -> Callable[[Any], str]:
    def text(value: Any) -> str:
        if isinstance(value, bool) or not isinstance(value, int if whole else (int, float)) or not value >= least:
            raise ValueError(f"a {'whole ' if whole else ''}number, {least} or more")
        return str(value)

    return text


def _one_of(*words: str) -> Callable[[Any], str]:
    def text(value: Any) -> str:
        if value not in words:
            raise ValueError(f"one of {', '.join(words)}")
        return str(value)

    return text


def _names(pattern: str, what: str, many: bool = False) -> Callable[[Any], str]:
    def text(value: Any) -> str:
        names = value if many else [value]
        if not isinstance(names, list) or not all(isinstance(n, str) and re.fullmatch(pattern, n) for n in names):
            raise ValueError(what)
        return ",".join(names)

    return text


_hosts = _names(r"\.?[a-z0-9-]+(\.[a-z0-9-]+)+", "a list of host names, such as api.census.gov or .usgs.gov", many=True)

#: The settings a profile may hold, each with what it takes: whatever decides who may spend how much on
#: what, and which features are on. ``test_profiles.py`` reads each one back through the code that uses
#: it. Where 0 is allowed it has a meaning of its own, no limit or none; where it is not, the code that
#: reads the setting would take it for something else.
SETTINGS: Dict[str, Callable[[Any], str]] = {
    # What a person and the deployment may spend, and how much runs at once.
    "AGENT_DAILY_CREDIT_LIMIT": _number(0, whole=False),
    "AGENT_LUMEN_POOL_COINS": _number(1, whole=False),
    "AGENT_MAX_TURNS": _number(0),
    "AGENT_MAX_TURNS_PER_USER": _number(0),
    "AGENT_TURN_DEADLINE_SECONDS": _number(0, whole=False),
    # Which model answers when a request names none.
    "AGENT_LLM_PROVIDER": _one_of("openai", "anvilgpt", "lumen"),
    "LUMEN_MODEL": _names(r"[\w.:/-]+", "a model's id"),
    # How a turn works.
    "AGENT_LOOP": _one_of("single", "peers"),
    "AGENT_VALIDATION": _flag,
    "AGENT_ASK_USER": _flag,
    "AGENT_ASK_USER_MAX": _number(0),
    "AGENT_SUBAGENTS": _flag,
    "AGENT_SUBAGENTS_PER_TURN": _number(1),
    "AGENT_SUBAGENT_MAX_STEPS": _number(1),
    # The web, and downloads of public data.
    "AGENT_WEB_ENABLED": _flag,
    "AGENT_WEB_MAX_SEARCHES_PER_TURN": _number(0),
    "AGENT_WEB_MAX_FETCHES_PER_TURN": _number(0),
    "AGENT_PUBLIC_FETCH": _flag,
    "AGENT_PUBLIC_FETCH_HOSTS": _hosts,
    "AGENT_PUBLIC_FETCH_PER_TURN": _number(1),
    "AGENT_PUBLIC_FETCH_MAX_MB": _number(1),
    # How large a sweep of satellite embeddings may be: asked about above the first, refused above the second.
    "AGENT_EMBED_ASK_ABOVE_TILES": _number(0),
    "AGENT_EMBED_MAX_TILES": _number(0),
    # Code runs, and what they may reach.
    "AGENT_CODE_EXEC": _flag,
    "AGENT_CODE_EXEC_EGRESS": _one_of("off", "packages", "geodata", "all"),
    "AGENT_CODE_EXEC_EGRESS_ALLOW_ALL": _flag,
    "AGENT_CODE_EXEC_EGRESS_HOSTS": _hosts,
    "AGENT_CODE_EXEC_EGRESS_BLOCK": _hosts,
    "AGENT_CODE_EXEC_EGRESS_MAX_REQUESTS": _number(1),
    "AGENT_CODE_EXEC_EGRESS_MAX_MB": _number(1),
    "AGENT_CODE_EXEC_EGRESS_PER_MINUTE": _number(1),
    "AGENT_NOTEBOOK_KERNEL": _one_of("sandbox", "hub"),
    "AGENT_NOTEBOOK_KERNELS_MAX": _number(1),
    "AGENT_NOTEBOOK_KERNELS_PER_USER": _number(1),
    "AGENT_NOTEBOOK_KERNEL_IDLE_S": _number(60, whole=False),
    # What a person may keep, and for how long.
    "AGENT_SKILLS_MAX_PER_USER": _number(1),
    "AGENT_SKILLS_MAX_FILES": _number(1),
    "AGENT_SKILLS_MAX_MB": _number(1),
    "AGENT_SKILLS_GITHUB_MAX_MB": _number(1),
    "AGENT_EXAMPLES_MAX_PER_USER": _number(1),
    "AGENT_EXAMPLES_MAX_STEPS": _number(1),
    "AGENT_EXAMPLES_MAX_FILES": _number(1),
    "AGENT_EXAMPLES_MAX_MB": _number(1),
    "AGENT_CONVERSATION_LOG": _flag,
    "AGENT_CONVERSATION_LOG_TTL_DAYS": _number(0),
    "AGENT_FILE_RETENTION_DAYS": _number(0, whole=False),
    "AGENT_FILES_MAX_MB_PER_USER": _number(0),
    "AGENT_UPLOAD_MAX_MB": _number(0),
    # Admin mode.
    "AGENT_ADMIN_MAX_RUNS": _number(1),
    "AGENT_ADMIN_AUTO_ROUNDS": _number(0),
}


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
    #: Who may do what, in the words of ``WHO``, and the settings, as the environment holds them.
    access: Mapping[str, str] = field(default_factory=dict)
    settings: Mapping[str, str] = field(default_factory=dict)

    def tool(self, name: str) -> Mapping[str, Any]:
        return self.tools.get(name) or {}

    def environment(self) -> Dict[str, str]:
        """What this profile decides, as the settings that the code reads."""
        return {**{RIGHTS[right]: str(WHO[who]) for right, who in self.access.items()}, **self.settings}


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


def _read(path: Path, text: Optional[str] = None) -> Dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8") if text is None else text)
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
    access = raw.get("access", {})
    if not isinstance(access, dict) or set(access) - set(RIGHTS):
        raise PluginError(f"profile {path}: access takes {', '.join(RIGHTS)}")
    for right, who in access.items():
        if not isinstance(who, str) or who not in WHO or (right == "use" and who == "nobody"):
            raise PluginError(f"profile {path}: access.{right} must be one of "
                              f"{', '.join(w for w in WHO if right != 'use' or w != 'nobody')}")
    settings = raw.get("settings", {})
    if not isinstance(settings, dict):
        raise PluginError(f"profile {path}: settings must map names to values")
    for name, value in settings.items():
        if name not in SETTINGS:
            raise PluginError(f"profile {path}: settings cannot hold {name}. Secrets and addresses stay in the "
                              f"environment. A profile holds {', '.join(SETTINGS)}")
        try:
            SETTINGS[name](value)
        except ValueError as exc:
            raise PluginError(f"profile {path}: settings.{name} must be {exc}") from None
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
    """The profile ``ref`` names, or is, with the profiles it extends merged under it."""
    chain: List[Tuple[Path, Dict[str, Any]]] = []
    path: Optional[Path]
    if ref.lstrip().startswith("{"):
        raw = _read(Path(ENV), ref)
        chain.append((Path(ENV), raw))
        path = _path(raw["extends"]) if raw.get("extends") else None
    else:
        path = _path(ref)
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
        access=dict(merged.get("access") or {}),
        settings={name: SETTINGS[name](value) for name, value in (merged.get("settings") or {}).items()},
    )


def current(env: Optional[Mapping[str, str]] = None) -> Profile:
    """The deployment's profile: what ``AGENT_PROFILE`` names or holds, or none."""
    ref = ((os.environ if env is None else env).get(ENV) or "").strip()
    return load(ref) if ref else NONE


def _plain(text: str) -> Any:
    """A setting's text in one form, so that ``1`` and ``true``, or ``3`` and ``3.0``, are one answer."""
    words = sorted(w.strip().lower() for w in text.split(",") if w.strip())
    if len(words) != 1:
        return words
    word = {"true": "1", "yes": "1", "on": "1", "false": "0", "no": "0", "off": "0", "none": "0"}.get(words[0], words[0])
    try:
        return float(word)
    except ValueError:
        return word


def apply(env: Optional[MutableMapping[str, str]] = None) -> Profile:
    """Put what the deployment's profile decides into the environment, where the code reads it. Every
    process of a deployment does this as it starts, so they cannot disagree about a limit.

    An environment that already sets one of these to something else stops the process, with both values:
    a line left in ``.env`` would otherwise undo a rule of the release without a word."""
    env = os.environ if env is None else env
    chosen = current(env)
    decided = chosen.environment()
    called = {name: f"{name} (access.{right})" for right, name in RIGHTS.items()}
    other = [f"{called.get(name, name)} is {env[name].strip()!r} there and {value!r} here" for name, value in decided.items()
             if (env.get(name) or "").strip() and _plain(env[name]) != _plain(value)]
    if other:
        raise PluginError(f"the {chosen.name} profile and the environment disagree: {'; '.join(other)}. Take the "
                          f"setting out of the environment, or change the profile ({ENV} can hold one that extends it)")
    env.update({name: value for name, value in decided.items() if not (env.get(name) or "").strip()})
    return chosen


__all__ = ["ADMIN_SCOPES", "DIRECTORY", "ENV", "EVERYONE", "NOBODY", "NONE", "PluginError", "Profile", "RIGHTS",
           "SETTINGS", "WHO", "apply", "current", "load"]
