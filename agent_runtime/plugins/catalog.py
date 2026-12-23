"""The plugin list, as a person reads it: what each plugin is, whether it is on, and its tools.

Read-only. ``GET /agent/plugins`` returns ``describe()``, and the map UI's Tools tab draws it
under Installed. Nothing here changes what is loaded: that is ``AGENT_PLUGINS_DISABLED`` and a restart.

A plugin's gate is code (``when``), so its state is found by asking, not by reading a field: the
registry is asked what it would bind for a turn with no file and for a turn with one, on each
loop. The tools are the names those four resolutions produce. Resolving builds the tools, as
every turn does, so the answer is cached for a minute.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from agent_runtime.plugins.context import TurnContext
from agent_runtime.plugins.manifest import HOOKS, PEERS, Plugin

logger = logging.getLogger(__name__)

DISABLED_ENV = "AGENT_PLUGINS_DISABLED"
CACHE_SECONDS = 60.0

ON, OFF, DISABLED = "on", "off", "disabled"

_LOCK = threading.Lock()
_CACHE: Dict[str, Any] = {"at": 0.0, "value": None}


def _flag_on(name: str) -> bool:
    return (os.getenv(name) or "").strip().lower() in ("1", "true", "yes", "on")


# Plugins whose tools are not built for the list, with what the list says instead. Listing the
# MCP tools means a call to the MCP server, and a settings page must not wait on one.
_NOT_RESOLVED = {"mcp": "its tools are whatever the MCP server lists when a turn runs"}


def _unified_by_default() -> bool:
    """Whether a turn with no request option runs as one retrieving-and-analysing agent."""
    try:
        from agent_runtime import single_loop
        from agent_runtime.supervisor.graph import unified_peer_enabled

        return bool(unified_peer_enabled(None)) or single_loop.selected()
    except Exception:  # noqa: BLE001
        return False


def _contexts(peer: str) -> List[TurnContext]:
    """A turn with no file and a turn with one, as this deployment builds them when the request
    chooses nothing. None for the code peer where the single loop is the default: that loop
    resolves as the analyze peer and takes both peers' plugins (``TurnContext.loops``)."""
    from agent_runtime.langchain_mcp_tools import mcp_tools_enabled

    single = _single_loop_by_default()
    if single and peer != "analyze":
        return []
    unified = _unified_by_default()
    out = [TurnContext(peer=peer, thread_id="plugin-catalog", input_file_ids=files,
                       include_mcp_tools=mcp_tools_enabled(), unified=unified)
           for files in ([], ["file_000000000000"])]
    # A turn of the single loop carries this handle (single_loop.py), and a plugin for the single
    # loop only gates on it. Without it here such a plugin was listed "off" in the deployment
    # whose default it is, and its panel could not be opened (stage NB1).
    if single:
        for ctx in out:
            ctx.handles["single_loop"] = True
    return out


def _single_loop_by_default() -> bool:
    try:
        from agent_runtime import single_loop

        return single_loop.selected()
    except Exception:  # noqa: BLE001
        return False


def _kind(plugin: Plugin) -> str:
    if getattr(plugin, "tools", None):
        return "tools"
    if getattr(plugin, "before_tool", None):
        return "guard"
    if getattr(plugin, "after_tool", None):
        return "delivery"
    if getattr(plugin, "on_request_error", None):
        return "recovery"
    if getattr(plugin, "restrict", None):
        return "narrowing"
    if getattr(plugin, "result_note", None):
        return "guidance"
    return "check"


def _unmet(plugin: Plugin) -> Optional[str]:
    """Why a loaded plugin binds nothing in this deployment, from what its manifest declares."""
    if plugin.requires_flag and not _flag_on(plugin.requires_flag):
        return f"needs {plugin.requires_flag}=1"
    if plugin.requires_extraction:
        from agent_runtime.extraction_flag import FLAG_ENV, extraction_enabled

        if not extraction_enabled():
            return f"needs the extraction bundle ({FLAG_ENV}=1)"
    if plugin.requires_skills:
        from agent_runtime.capability_registry import skills_available

        if not skills_available():
            return "no skill is installed"
    return None


def _when_phrase(without_files: bool, with_files: bool) -> str:
    if without_files and with_files:
        return "every turn"
    if with_files:
        return "when a file is attached"
    if without_files:
        return "when no file is attached"
    return ""


def turns(registry: Any) -> List[Tuple[TurnContext, List[str], List[Any]]]:
    """The turns this deployment runs for the caller when the request chooses nothing: each turn, the
    plugins whose gate is open in it, and the tools its model gets (``prepare_peer_tools`` takes out what
    a client without a map does not get). MCP's are not among them."""
    from agent_runtime import create_mode, map_control
    from agent_runtime.client_profile import chat_only
    from agent_runtime.executor_factory import prepare_peer_tools

    # The map UI sends the map's layers with each request, so map_control (stage 117) is resolved as
    # those turns resolve it, not as "off".
    map_token = map_control.set_state([])
    # Likewise create mode: it is there to enter, so its gate is read as the turn the user switched it
    # on would read it (stage 152). Read with the toggle off, it was "off" on every deployment, and
    # the page could not tell that from one that left it out or had no code execution to test drafts
    # with. A chat-only client has no toggle.
    create_token = create_mode.set_on(not chat_only())
    found = []
    try:
        for peer in sorted(PEERS):
            for ctx in _contexts(peer):
                try:
                    found.append((ctx, registry.plan(ctx), prepare_peer_tools(
                        registry.resolve_tools(ctx, exclude=tuple(_NOT_RESOLVED)))))
                except Exception:  # noqa: BLE001 - the other turns are still told
                    logger.exception("plugin catalog: could not resolve the %s tools", peer)
    finally:
        create_mode.reset(create_token)
        map_control.reset_state(map_token)
    return found


def _build() -> Dict[str, Any]:
    from agent_runtime import identity
    from agent_runtime import plugins as _plugins
    from agent_runtime.plugin_prefs import as_all_installed

    # Built as nobody: the list is cached and shared by every caller, so it must describe the
    # deployment, not whoever happened to miss the cache. A caller's own switches (stage 125) and
    # installed tools would otherwise leak into everyone's list for the cache's lifetime.
    # A Market built-in (stage 182) is drawn as the deployment has it, as if installed; each
    # caller's own installs come from GET /agent/tool-switches, like their switches.
    with identity.as_nobody(), as_all_installed():
        return _build_rows(_plugins.registry())


def _build_rows(registry: Any) -> Dict[str, Any]:
    open_gate: Dict[str, Set[bool]] = {}          # plugin id -> {has_files...} where it binds
    tools: Dict[str, List[str]] = {}
    built: Set[str] = set()
    for ctx, planned, bound in turns(registry):
        for plugin_id in planned:
            open_gate.setdefault(plugin_id, set()).add(ctx.has_files)
        owner = ctx.handles.get("tool_owner") or {}
        built.update(owner.values())
        for name in (getattr(tool, "name", None) for tool in bound):
            names = tools.setdefault(owner.get(name, ""), [])
            if name not in names:
                names.append(name)

    rows: List[Dict[str, Any]] = []
    for plugin_id in sorted(registry.known):
        plugin = registry.known[plugin_id]
        kind = _kind(plugin)
        row: Dict[str, Any] = {
            "id": plugin_id, "kind": kind,
            "about": plugin.about or plugin.summary or "",
            "loops": sorted(plugin.peers),
            "tools": tools.get(plugin_id, []),
            "enabled_by": plugin.enabled_by,
            # "install": offered in the Tools tab's Market, off until a user installs it (stage 182).
            "offer": plugin.offer,
            # What it can do in a turn, for its settings page (stage 193.12): the attach points it
            # uses, the stream events it sends and the request fields it reads. Facts of the
            # manifest, the same for every caller.
            "hooks": [h for h in HOOKS if h != "tools" and getattr(plugin, h, None) is not None],
            "events": sorted(plugin.events),
            "request_fields": sorted(plugin.request_fields),
        }
        if plugin.panel is not None:
            row["panel"] = dict(plugin.panel)
        local_dir = (getattr(registry, "local", None) or {}).get(plugin_id)
        if local_dir:
            # A local-mode owner's own plugin (stage 233): not code this repository reviewed.
            row["origin"] = {"local": local_dir}
        gates = open_gate.get(plugin_id, set())
        if plugin_id in registry.left_out:
            name = getattr(registry.profile, "name", "")
            by = (DISABLED_ENV if plugin_id in getattr(registry, "disabled_by_env", ()) or not name
                  else f"the {name} profile")
            row.update(state=DISABLED, when="", note=f"left out by {by}")
        elif kind != "tools":
            # A check or a guard binds no tool; whether it speaks is its own condition.
            row.update(state=ON, when=plugin.enabled_by or "every turn", note="")
        elif _unmet(plugin):
            row.update(state=OFF, when="", note=_unmet(plugin))
        elif not gates:
            row.update(state=OFF, when="",
                       note=plugin.enabled_by or "its gate is closed in this deployment")
        elif plugin_id in _NOT_RESOLVED:
            row.update(state=ON, when=_when_phrase(False in gates, True in gates),
                       note=_NOT_RESOLVED[plugin_id])
        elif not row["tools"]:
            row.update(state=OFF, when="", note=(
                "its tools draw on the map, which this deployment leaves out" if plugin_id in built else
                "loaded, but it binds no tool here (its backend is not installed)"))
        else:
            row.update(state=ON, when=_when_phrase(False in gates, True in gates), note="")
        if plugin_id == "create_mode" and row["state"] == ON:
            # Its gate was read with the toggle on (see turns): on means there to enter, on the
            # turns the user switches it on, not every turn.
            row["when"] = "on the turns the user switches it on (the composer's Create toggle)"
        rows.append(row)
    from agent_runtime import access

    counts = {state: sum(1 for r in rows if r["state"] == state) for state in (ON, OFF, DISABLED)}
    chosen = getattr(registry, "profile", None)
    return {"plugins": rows, "counts": counts, "disabled_setting": DISABLED_ENV,
            "profile": {"name": chosen.name, "about": chosen.about} if chosen and chosen.name else None,
            # Whether anything can be in the Market here (stage 365): what people share, or a built-in to install.
            "market": not access.off("share") or any(r["offer"] == "install" and r["state"] != DISABLED for r in rows),
            "note": ("Read-only. A plugin is left out with "
                     f"{DISABLED_ENV}=<id>,<id> and a restart of the agent.")}


def brief() -> Dict[str, Any]:
    """Each known plugin's id and whether it is loaded or left out (``loaded`` / ``disabled``), and
    the profile: read off the registry, nothing resolved, nothing cached (stage 158). For the page,
    which leaves out the page plugins that front a left-out one before it renders."""
    from agent_runtime import plugins as _plugins

    registry = _plugins.registry()
    rows = [{"id": pid, "state": DISABLED if pid in registry.left_out else "loaded"}
            for pid in sorted(registry.known)]
    chosen = getattr(registry, "profile", None)
    return {"plugins": rows, "profile": chosen.name if chosen and chosen.name else None}


def describe(*, fresh: bool = False) -> Dict[str, Any]:
    """The plugin list. Cached for ``CACHE_SECONDS``: building it builds every toolset."""
    with _LOCK:
        now = time.monotonic()
        if not fresh and _CACHE["value"] is not None and now - _CACHE["at"] < CACHE_SECONDS:
            return _CACHE["value"]
        value = _build()
        _CACHE.update(at=now, value=value)
        return value


def clear_cache() -> None:
    with _LOCK:
        _CACHE.update(at=0.0, value=None)
