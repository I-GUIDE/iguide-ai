"""What the loop is told about tools this user does not have this turn (architecture stage 191).

Two notes, each added to the system prompt only when it has something to say:

- **Switched off.** The built-ins with tools this user switched off for their own turns (stage 185).
  Measured live (stage 125): with terrain switched off and no word about it, "compute the slope
  map around Urbana" spent 105 s on workarounds (a geodata search, code that tried to fetch
  elevation) before giving up. Told, the model can say which tools are off and where to switch
  them back on.
- **Not installed.** The Market built-ins this user has not installed whose gate is open this turn
  (stage 182), so the model never points at a tool that would not bind.

Until stage 191 the host appended both itself, in ``plugins.with_sections``, from text kept in
``plugin_prefs``. The text is the plugin's now, so a change to what the model is told (item 3 of
``docs/to-be-tested.md``) is a change to one package, which admin mode's plugin scope can make.
The data it reads (who switched what off, what is installed) stays in ``plugin_prefs``.

It binds no tool. Its order puts its text after every other plugin's section, where the host put
it, so the prompt is the same bytes it was.
"""
from __future__ import annotations

from typing import Any, List, Optional

from agent_runtime.plugins.manifest import BOTH, Plugin

SWITCHED_OFF = ("\nThe user switched off these built-in tools for their own turns, so they are not "
                "available: {tools}. If the request needs one, say so plainly and that they can "
                "switch it back on under Tools > Installed > Built-in tools, instead of working "
                "around it.\n")

NOT_INSTALLED = ("\nThese tools are available to install but this user has not installed them, so "
                 "they are not in this turn: {tools}. If the request needs one, say so and that "
                 "they can install it under Tools > Market, instead of working around it.\n")


def _describe(plugin: Any) -> str:
    about = getattr(plugin, "about", None) or getattr(plugin, "summary", None) or ""
    return f"{plugin.id} ({about})" if about else plugin.id


def switched_off_note() -> str:
    """The note about the caller's switched-off built-ins, or "" for none. Only tools the request
    could need: a helper switched off, or create mode (which needs the user's own toggle anyway),
    is nothing the model should mention (stage 185)."""
    from agent_runtime import plugin_prefs, plugins

    reg = plugins.registry()
    parts: List[str] = []
    for pid in sorted(plugin_prefs.switched_off_for_turn()):
        try:
            plugin = reg.get(pid)
        except Exception:  # noqa: BLE001
            continue
        if plugin.tools is not None and pid != "create_mode" and plugin.offer != "install":
            parts.append(_describe(plugin))
    return SWITCHED_OFF.format(tools="; ".join(parts)) if parts else ""


def not_installed_note(ctx: Any) -> str:
    """The note about Market built-ins the caller could install, or "" for none. Only those whose
    gate is open this turn."""
    from agent_runtime import plugin_prefs, plugins

    try:
        missing = sorted(plugin_prefs.not_installed_for_turn())
    except Exception:  # noqa: BLE001
        return ""
    reg = plugins.registry()
    parts: List[str] = []
    for pid in missing:
        try:
            plugin = reg.get(pid)
            if not plugin.when(ctx):
                continue
        except Exception:  # noqa: BLE001 - a gate that raises reads as closed
            continue
        parts.append(_describe(plugin))
    return NOT_INSTALLED.format(tools="; ".join(parts)) if parts else ""


def prompt_sections(ctx: Any) -> Optional[List[str]]:
    notes = [n for n in (switched_off_note(), not_installed_note(ctx)) if n]
    return notes or None


PLUGIN = Plugin(
    id="tool_availability", peers=BOTH, order=999,
    prompt_sections=prompt_sections,
    about="tells the model which tools this user switched off or has not installed",
    # Stage 200: with every plugin off, this one was off too and the prompt said nothing.
    always_on="it tells the model which tools you switched off, so it can say so",
)
