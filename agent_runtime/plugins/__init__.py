"""Plugins: the agent's toolsets, capability clauses and checks as declared units (stage 107).

A plugin is a manifest (``Plugin``) plus implementations of the host's hooks (``hookspecs``). The
registry validates every manifest when it is built, and resolves the tools a loop binds for one
turn from a ``TurnContext``. ``docs/plugin-system-plan.md`` has the design and its sources.

    from agent_runtime import plugins
    tools = plugins.registry().resolve_tools(plugins.TurnContext(peer="analyze", thread_id=tid))
"""
from agent_runtime.plugins.context import TurnContext
from agent_runtime.plugins.hookspecs import hookimpl
from agent_runtime.plugins.manifest import Plugin, PluginError, ToolFlags
from agent_runtime.plugins.host import PluginRegistry, registry, reset_registry



def tools_flagged(flag: str) -> frozenset:
    """The names of the loaded plugins' tools carrying *flag* (a ``ToolFlags`` field). Empty when
    the registry cannot be read: a filter built on it then removes nothing extra."""
    try:
        return registry().tool_names_flagged(flag)
    except Exception:  # noqa: BLE001
        return frozenset()


__all__ = ["Plugin", "PluginError", "PluginRegistry", "ToolFlags", "TurnContext", "hookimpl",
           "registry", "reset_registry", "tools_flagged"]
