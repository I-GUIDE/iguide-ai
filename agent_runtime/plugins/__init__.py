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



def with_sections(prompt: str, ctx: TurnContext, *, exclude=()) -> str:
    """A loop's system prompt for this turn: *prompt*, then what each loaded plugin adds
    (``prompt_sections``), then the host's own note about built-ins the caller switched off.

    The base prompt always comes first and unchanged, so the part every turn shares stays the
    same bytes (the provider's prompt cache keys on a prefix). Never raises: a registry that
    cannot be read returns the prompt as it was."""
    try:
        from agent_runtime import plugin_prefs

        parts = [text for _, text in registry().prompt_sections(ctx, exclude=exclude)]
        parts.append(plugin_prefs.note_for_turn())
        parts.append(plugin_prefs.market_note(ctx))
    except Exception:  # noqa: BLE001
        import logging

        logging.getLogger(__name__).exception("prompt sections could not be read; the prompt "
                                              "goes without them")
        return prompt
    return prompt + "".join(p if p.startswith("\n") else "\n" + p for p in parts if p)


def stream_events() -> frozenset:
    """The stream events the loaded plugins declare (the map's ``map_layer`` and ``map_action``).
    The server forwards these to the client as they are. Empty when the registry cannot be read."""
    try:
        return registry().stream_events()
    except Exception:  # noqa: BLE001
        return frozenset()


def tools_flagged(flag: str) -> frozenset:
    """The names of the loaded plugins' tools carrying *flag* (a ``ToolFlags`` field). Empty when
    the registry cannot be read: a filter built on it then removes nothing extra."""
    try:
        return registry().tool_names_flagged(flag)
    except Exception:  # noqa: BLE001
        return frozenset()


__all__ = ["Plugin", "PluginError", "PluginRegistry", "ToolFlags", "TurnContext", "hookimpl",
           "registry", "reset_registry", "stream_events", "tools_flagged", "with_sections"]
