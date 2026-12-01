"""The map, as a plugin: what the host does with a tool's result when the client has a map
(plugin-system-plan.md, "A small core, and everything else a plugin", step 4; architecture
stage 138).

A tool result that carries a layer (``map_layer`` / ``map_layers``, or a geometry the delivery
boundary can build one from) is drawn on the client's map, and a ``map_action`` result changes
layers already there. Both used to be a block in the trace callback
(``streaming_trace.on_tool_end``), which named the map in the code every tool result passes. Here
it is this plugin's ``after_tool``, and the two stream events it sends are declared in its
manifest, so the server forwards them because a loaded plugin declares them and not by name.

With this plugin left out (``AGENT_PLUGINS_DISABLED=map``) no layer is sent and no ``map_action``
is applied, whatever the tools return. The map's tools are still their own plugins
(``map_delivery``, ``map_control``).

It binds no tool, so there is nothing for a user to switch off.
"""
from __future__ import annotations

from typing import Any, Mapping

from agent_runtime.plugins.manifest import BOTH, Plugin

#: The stream events this plugin sends. Additive: a client that ignores them is unaffected.
MAP_LAYER, MAP_ACTION = "map_layer", "map_action"


def deliver(call: Mapping[str, Any], result: Mapping[str, Any], ctx: Any) -> None:
    """Send the layers a tool result delivers, and the change a ``map_action`` result asks for.

    The result's text is whole here. The trace's own copy of it is cut for display and is not
    reliably parseable, which is why this never read that one.
    """
    from agent_runtime import map_control
    from agent_runtime.client_profile import chat_only
    from agent_runtime.map_layers import build_map_layers
    from agent_runtime.streaming_trace import emit_trace_event

    # A chat-only client draws nothing, so nothing is sent to it (client_profile).
    if chat_only():
        return
    content = result.get("content")
    for layer in build_map_layers(str(call.get("name") or ""), content):
        # The layer joins what the agent is told is on the map, so a `map_action` later in this
        # turn can name it.
        map_control.note_delivered(layer)
        emit_trace_event(MAP_LAYER, layer)
    action = map_control.event_from_output(content)
    if action:
        emit_trace_event(MAP_ACTION, action)


PLUGIN = Plugin(
    id="map", peers=BOTH, order=96,
    after_tool=deliver,
    events=frozenset({MAP_LAYER, MAP_ACTION}),
    about="draws the layers tools produce on the user's map, and applies changes to layers "
          "already there",
    enabled_by="a client with a map (not a chat-only turn)",
)
