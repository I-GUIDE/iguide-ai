"""Trusted local plugins: route 3 of docs/plugin-system-plan.md (architecture stage 233).

A machine's owner, running the agent for themselves in local mode, can load plugins of their own
into the agent's process, with every attach point a built-in has (the loop included, as in dsh):

    AGENT_MODE=local AGENT_LOCAL_PLUGINS=/path/to/my_plugins python3 api/server.py

Each directory named (several are separated like ``PATH``) holds packages in the built-ins' own
layout, ``<id>/__init__.py`` defining ``PLUGIN``, checked by the same ``packages.discover``.

Refused in every other mode, as ``AGENT_CODE_EXEC_NETWORK`` is: this is code the reviewers of this
repository never read, running with the agent's own credentials, so it is for the person whose
machine it is and nobody else's turns. A deployment that inherits the variable stops at boot rather
than running it. A user's plugin on a shared deployment runs in the sandbox instead
(``agent_runtime/sandboxed_plugins.py``).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List, Tuple

from agent_runtime.plugins.manifest import Plugin, PluginError

ENV = "AGENT_LOCAL_PLUGINS"


def directories() -> List[Path]:
    raw = os.getenv(ENV) or ""
    return [Path(p).expanduser() for p in raw.split(os.pathsep) if p.strip()]


def discover_local() -> Tuple[List[Plugin], Dict[str, str]]:
    """The plugins of every directory ``AGENT_LOCAL_PLUGINS`` names, and each one's directory.
    Raises ``PluginError`` outside local mode, for a directory that is not there, and for any
    package rule ``packages.discover`` enforces."""
    dirs = directories()
    if not dirs:
        return [], {}
    from agent_runtime.deployment_mode import current_mode, is_local

    if not is_local():
        raise PluginError(f"{ENV} is for local mode only (AGENT_MODE=local); this process runs in "
                          f"{current_mode()!r} mode. Unset it, or run the plugins in the sandbox "
                          "as a user's tool")
    from agent_runtime.plugins.packages import discover

    plugins: List[Plugin] = []
    origin: Dict[str, str] = {}
    for d in dirs:
        if not d.is_dir():
            raise PluginError(f"{ENV}: {str(d)!r} is not a directory")
        for plugin in discover(d):
            if plugin.id in origin:
                raise PluginError(f"{ENV}: plugin {plugin.id!r} is in both {origin[plugin.id]} "
                                  f"and {d}")
            plugins.append(plugin)
            origin[plugin.id] = str(d)
    return plugins, origin
